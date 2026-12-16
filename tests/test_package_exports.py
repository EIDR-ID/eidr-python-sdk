"""The top-level package's lazy client names (FCR CM-01, CR-26).

``eidr`` serves the client names lazily through ``__getattr__`` so that
``import eidr`` never needs httpx. Two things must stay true around that:
a type checker sees the real classes (the ``TYPE_CHECKING`` import), and
``from eidr import *`` works on a base install (the runtime ``__all__``
filter). The static import list is checked against ``_LAZY_CLIENT_NAMES``
here because nothing else would notice the two drifting apart.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest

import eidr
import eidr.client


def _type_checking_names() -> set[str]:
    tree = ast.parse(Path(eidr.__file__).read_text(encoding="utf-8"))
    for node in tree.body:
        if (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "TYPE_CHECKING"
        ):
            names: set[str] = set()
            for stmt in node.body:
                assert isinstance(stmt, ast.ImportFrom)
                assert stmt.module == "eidr.client"
                names.update(alias.name for alias in stmt.names)
            return names
    raise AssertionError("eidr/__init__.py has no `if TYPE_CHECKING:` block")


def test_static_import_matches_the_lazy_names() -> None:
    assert _type_checking_names() == set(eidr._LAZY_CLIENT_NAMES)


def test_every_lazy_name_resolves_from_eidr_client() -> None:
    for name in eidr._LAZY_CLIENT_NAMES:
        assert getattr(eidr, name) is getattr(eidr.client, name), name


def _run(code: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    # The child must import this tree's eidr, not an installed copy.
    src = str(Path(eidr.__file__).resolve().parents[1])
    env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, check=False
    )


def test_import_eidr_stays_lazy() -> None:
    result = _run("import sys, eidr; assert 'httpx' not in sys.modules, 'httpx loaded'")
    assert result.returncode == 0, result.stderr


def test_star_import_without_httpx() -> None:
    # Simulate a base install: block httpx before eidr is imported.
    code = (
        "import sys\n"
        "class Block:\n"
        "    def find_spec(self, name, path=None, target=None):\n"
        "        if name == 'httpx' or name.startswith('httpx.'):\n"
        "            raise ModuleNotFoundError(name)\n"
        "        return None\n"
        "sys.meta_path.insert(0, Block())\n"
        "import importlib.util\n"
        "_orig = importlib.util.find_spec\n"
        "importlib.util.find_spec = lambda n, *a: None if n == 'httpx' else _orig(n, *a)\n"
        "ns = {}\n"
        "exec('from eidr import *', ns)\n"
        "assert 'ContentRecord' in ns and 'Client' not in ns, sorted(ns)\n"
    )
    result = _run(code)
    assert result.returncode == 0, result.stderr


def test_star_import_with_httpx_exports_the_client() -> None:
    result = _run("ns = {}\nexec('from eidr import *', ns)\nassert 'Client' in ns")
    assert result.returncode == 0, result.stderr


def test_private_modules_named_in_stability_exist() -> None:
    # STABILITY.md once listed two models modules that never existed (FCR
    # BA-15). Every `eidr.<pkg>._<name>` it names must be a real module.
    import importlib.util
    import re

    stability = Path(eidr.__file__).resolve().parents[2] / "STABILITY.md"
    if not stability.exists():  # the sdist does not ship STABILITY.md
        pytest.skip("STABILITY.md is not in this tree")
    text = stability.read_text(encoding="utf-8")
    names = set(re.findall(r"`(eidr\.[a-z_.]*\._[a-z_]+)`", text))
    assert names, "no private module names found; did the STABILITY.md wording change?"
    missing = sorted(n for n in names if importlib.util.find_spec(n) is None)
    assert not missing, missing
