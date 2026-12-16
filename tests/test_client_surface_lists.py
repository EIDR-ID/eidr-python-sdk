"""One statement of the client surface (FCR AA-08).

``eidr.client.__all__`` is the public API (STABILITY.md). The underscore
modules keep their own ``__all__`` as the intra-package surface, each
headed by a comment saying so; these tests keep both lists honest, in
the spirit of the package-level check in tests/test_v1_polish.py.
"""

from __future__ import annotations

import importlib
import inspect
import pkgutil
from types import ModuleType

import pytest

import eidr.client


def _private_modules() -> list[ModuleType]:
    names = [
        info.name
        for info in pkgutil.iter_modules(eidr.client.__path__)
        if info.name.startswith("_") and not info.name.startswith("__")
    ]
    return [importlib.import_module(f"eidr.client.{name}") for name in sorted(names)]


#: _http.py, _async_http.py and _shared.py declare no list; nothing to check.
_WITH_ALL = [m for m in _private_modules() if hasattr(m, "__all__")]


def test_every_public_name_resolves() -> None:
    missing = [name for name in eidr.client.__all__ if not hasattr(eidr.client, name)]
    assert missing == []


@pytest.mark.parametrize("module", _WITH_ALL, ids=lambda m: m.__name__)
def test_private_all_names_only_what_the_module_has(module: ModuleType) -> None:
    listed = module.__all__
    assert [name for name in listed if not hasattr(module, name)] == []


@pytest.mark.parametrize("module", _WITH_ALL, ids=lambda m: m.__name__)
def test_private_all_lists_every_public_definition(module: ModuleType) -> None:
    """A public class or function defined in the module is on its list.

    The 2026-11-30 review found nine ``build_*`` helpers that
    _async_client.py imports missing from _operations.__all__.
    """
    listed = module.__all__
    defined = [
        name
        for name, obj in vars(module).items()
        if not name.startswith("_")
        and (inspect.isclass(obj) or inspect.isfunction(obj))
        and obj.__module__ == module.__name__
    ]
    assert [name for name in defined if name not in listed] == []


@pytest.mark.parametrize("module", _WITH_ALL, ids=lambda m: m.__name__)
def test_private_all_is_marked_as_intra_package(module: ModuleType) -> None:
    source = inspect.getsource(module)
    head = source[: source.index("\n__all__ =")]
    assert head.rstrip().endswith("The public API is eidr.client.__all__ (STABILITY.md).")
