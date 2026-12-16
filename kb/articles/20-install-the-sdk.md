# Installing the SDK

> **Path:** both   **Audience:** Anyone setting up the SDK for the first time.

The EIDR Python SDK installs from PyPI with pip. Which extras you need
depends on what you're doing — offline codec work needs nothing extra;
anything touching the network needs the `client` extra.

## Install

{include: inc-install-commands}

## Verify the install

Confirm the package imports and check the version:

```bash
python -c "import eidr; print(eidr.__version__)"
```

If you'll make network calls, confirm the client extra is present:

```bash
python -c "import eidr.client; print('client OK')"
```

A `ModuleNotFoundError` mentioning `httpx` means the `client` extra
isn't installed — re-run with `pip install 'eidr[client]'`.

## Which Python

The SDK requires Python 3.11 or newer. Check with `python --version`.
On systems with multiple Python installations, make sure you install
into the same interpreter you'll run your code with — a common source
of "it's installed but import fails" confusion. If in doubt, use a
virtual environment:

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install 'eidr[client]'
```

## The registries you can reach

Once installed, the SDK knows the EIDR environments out of the box:

{include: inc-registry-endpoints}

## Next steps

- [Your First Resolve](your-first-resolve) — make your first call
- [Credentials and Authentication](credentials-and-auth) — for writes

## Related

- [Registries and Environments](registries-and-environments)

## Reference

- [Troubleshooting](troubleshooting)
- [Stability and Versioning](stability-and-versioning)

{include: inc-support-footer}
