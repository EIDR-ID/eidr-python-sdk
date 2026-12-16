# Your First Resolve

> **Path:** guided   **Audience:** First-time SDK users. This is your first successful EIDR API call.

{include: inc-prereq-box-guided}

This walkthrough makes one API call: it looks up a known EIDR Content
record and prints its title. No credentials are required, because
reads against the public `resolve` service are anonymous.

## Step 1: Confirm the SDK is installed

You need the `client` extra for network calls:

{include: inc-install-commands}

Check it imports:

```bash
python -c "import eidr; print(eidr.__version__)"
```

If that prints a version number, you're ready. If it errors, see
[Troubleshooting](troubleshooting).

## Step 2: Resolve a record

Create a file `first_resolve.py`:

```python
from eidr import Client

# "resolve" is the public, read-only service. No credentials needed.
with Client("resolve") as client:
    record = client.resolve("10.5240/7791-8534-2C23-9030-8610-5")
    print("Title:", record.resource_name)
    print("Type: ", record.base.get("ReferentType"))
    print("ID:   ", record.id)
```

Run it:

```bash
python first_resolve.py
```

Expected output:

```
Title: The Great Train Robbery
Type:  Movie
ID:    10.5240/7791-8534-2C23-9030-8610-5
```

## What just happened

- **`Client("resolve")`** created a client pointed at EIDR's public
  read service. The `with` block ensures the client's network
  resources are cleaned up when you're done.
- **`client.resolve(...)`** fetched the record and returned a typed
  `ContentRecord`.
- **`record.resource_name`** and **`record.base[...]`** read fields
  off that typed object. `resource_name` is a convenience property;
  `base` is the record's field dictionary for everything else.

That record came back as a typed Python object, but you could have
asked for the same record as XML bytes or JSON instead — see
[Access Modes](access-modes-xml-json-objects).

## Try another

Any valid Content ID works. If you don't have one handy, search the
public web UI at ui.eidr.org for a title, copy its ID, and resolve it.
Or move on to [Querying Content](querying-content) to search from
code.

## If it didn't work

- **`ModuleNotFoundError: eidr`** — the SDK isn't installed in the
  Python you ran. See [Installing the SDK](install-the-sdk).
- **A network or TLS error** — see [Troubleshooting](troubleshooting);
  corporate networks sometimes need certificate configuration.
- **`EIDRNotFoundError`** — the ID doesn't exist or has a typo. Check
  the check digit; see [EIDR IDs Explained](eidr-ids-explained).

## Prerequisites

- [Installing the SDK](install-the-sdk)
- [The EIDR Data Model](the-data-model)

## Next steps

- [Resolving Records](resolving-records)

## Related

- [Access Modes: XML, JSON, and Python Objects](access-modes-xml-json-objects)

## Reference

- [Error Handling](error-handling)

{include: inc-support-footer}
