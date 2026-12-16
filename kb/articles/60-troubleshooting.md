# Troubleshooting

> **Path:** both   **Audience:** Anyone hitting a problem and looking for the cause and fix.

Symptom-to-fix for the issues that come up most. For the exception
types themselves, see [Error Handling](error-handling); to capture a
diagnostic, see [Tracing and Support Diagnostics](tracing-and-support).

## `ModuleNotFoundError: No module named 'eidr'`

The SDK isn't installed in the Python you're running. On systems with
multiple Python installations this is almost always an environment
mismatch — you installed into one interpreter and ran another.

- Confirm with `python -c "import sys; print(sys.executable)"` which
  Python you're running, and install into that one.
- A virtual environment avoids the ambiguity entirely. See
  [Installing the SDK](install-the-sdk).

## `ModuleNotFoundError` mentioning `httpx`

You have the base package but not the `client` extra, which the network
client needs. Install `pip install 'eidr[client]'`.

## `import eidr` loads the wrong version

If `eidr.__version__` or `eidr.__file__` points somewhere unexpected, a
different copy is shadowing the one you meant to use (a system-site or
user-site install taking precedence). Check `eidr.__file__` to see
which copy is loading, uninstall the stray copies, and reinstall into
the intended environment (editable, `pip install -e .`, if you're
developing the SDK itself).

## `EIDRCredentialsNotFoundError`

None of the four credential sources yielded a complete set.

Common causes: an `EIDR_CONFIG_FILE` pointing at a missing or
wrong-format file (it must be EIDR **XML**, not JSON), an incomplete
environment-variable triplet — all three of `EIDR_USER_ID`,
`EIDR_PARTY_ID` and `EIDR_PASSWORD` are needed, and two of them
count for nothing — or an `EIDR_CREDENTIALS_SOURCE` naming a source
that holds nothing.

{include: inc-credential-sources}

## `EIDRCredentialAmbiguityError`

The opposite problem: **more than one** source yielded a complete set,
so the SDK refused to choose. This is not a fallback chain, and there
is no first-one-wins rule — see the table above.

The error names the sources it found. Pick one:

```bash
export EIDR_CREDENTIALS_SOURCE=env      # or xml, json, aws
```

The usual cause is a `.secrets.json` in the working directory
alongside environment variables set for something else. On AWS it is
almost always a development `.secrets.json` shipped into the image
beside the task definition's environment variables. Pin the source in
the deployment configuration rather than deleting files to make the
error stop.

## A write fails with `EIDRReadOnlyRegistryError`

You pointed a write at the `resolve` service, which is read-only. Target
`production` or a sandbox instead. See
[Registries and Environments](registries-and-environments).

## `EIDRAuthenticationError` on a call that should work

The credentials are being rejected. Confirm the password is correct and
the User/Party IDs match the environment (sandbox credentials differ
from production). If the password contains shell metacharacters and you
set it via an environment variable, make sure the shell didn't mangle
it (quotes stored literally, characters interpreted). Verify with the
credential-load check in [Credentials and Authentication](credentials-and-auth).

## `Code 9` / `cvc-elt.4.2` on a modify

A schema-validity rejection, classically from hand-editing record XML
and breaking namespace context — most often around an Alternate ID's
`xsi:type`. Edit through the record object (`record.base[...]`), not raw
XML. Also ensure you're on SDK 1.1.1 or later, which fixed a codec bug
that could produce this on a resolve → modify → submit round-trip. See
[Working with Alternate IDs](working-with-alt-ids).

## A TLS or certificate error against eidr.org

```
CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate
```

Almost always **TLS inspection on your side**, not the registry.
Antivirus HTTPS scanning and corporate proxies terminate TLS locally and
re-sign each site with a certificate issued by their own root, which is
installed in your operating system's trust store. The CA bundle Python
libraries ship by default (certifi) cannot contain that root, so
verification fails — for *every* host, not only EIDR's.

eidr.org itself is fine. Measured 2026-09-20 from an uninspected
network path, all five hosts — `registry1`, `sandbox1`, `sandbox2`,
`sandbox2-mirror` and `resolve` — send a complete three-certificate
chain from a public CA, and a client using certifi alone verifies every
one of them.

To tell which case you are in, look at who issued the certificate you
are actually being shown, and check a host that has nothing to do with
EIDR:

```
openssl s_client -connect registry1.eidr.org:443 -servername registry1.eidr.org
openssl s_client -connect pypi.org:443 -servername pypi.org
```

An `issuer=` naming your antivirus or your employer on **both** is
inspection. (An earlier edition of this article blamed the registry's
chain. That came from measuring five EIDR hosts behind antivirus
inspection without checking any other host: all five showed the
inspector's single re-signed certificate, and so did everything else.)

If one host works under certifi and another fails, the difference is
still on your side: inspection products skip some hosts and processes,
and `truststore.inject_into_ssl()` anywhere in the process patches
verification for everything in the interpreter.

Verify against the operating system's trust store instead:

```python
from eidr import Client, registries
from eidr.client import TransportConfig

with Client(registries.RESOLVE, transport_config=TransportConfig(trust="system")) as client:
    record = client.resolve("10.5240/...")
```

**Since SDK 1.4.0:** install the `trust`
extra, `pip install 'eidr[trust]'`, and the SDK uses system trust by
default, with no code change; `trust="certifi"` opts out. For a
program's other HTTPS, `eidr.trust.ssl_context()` gives a system-trust
context and `eidr.trust.inject()` switches the whole process once.

On 1.3.1 and earlier, install the `truststore` package alongside the SDK if you can.
With it, `trust="system"` hands verification to the platform's own verifier
(schannel on Windows, Security framework on macOS) — exactly what a
browser on the same machine does, including whatever roots your
administrator has installed. Without it the setting falls back to
Python's default context loaded from the OS root store, which is enough
for an inspecting root that is installed there.

For a private registry behind a corporate CA, pass the bundle instead:
`TransportConfig(ca_bundle="/path/to/corporate-ca.pem")`. A directory
is read as OpenSSL's hashed-directory form.

Older EIDR code calls `truststore.inject_into_ssl()` at start-up. That
still works, but it changes TLS verification for everything in the
interpreter, including libraries that never asked. Prefer the
per-client setting, and where a process-wide switch is really needed,
call `eidr.trust.inject()` (SDK 1.4.0 and later) instead of truststore
directly.

**Do not reach for `verify_tls=False`.** It disables certificate
checking altogether, which is a far larger change than the problem
warrants. The SDK refuses to combine it with `trust` or `ca_bundle`
precisely so it cannot be mistaken for a trust setting.

## An extended-family search returns the same results as without it

If you are calling the registry directly rather than through the SDK,
this is almost certainly the cause: **`extendedFamily` is an attribute
on the request element, not a URL query parameter.** Sent on the URL,
the registry replies HTTP 200 with status Code 0 and the *unwidened*
result set. Nothing in the response says the parameter was dropped, so
the answer looks correct and is quietly missing records.

Measured on sandbox2 on 2026-09-12, `FindDescendants` from one series:

| How it was sent | Records |
|---|---|
| not sent | 156 |
| `?extendedFamily=true` on the URL | 156, the identical set |
| `extendedFamily="true"` on the element | 157 |

The correct form is the attribute:

```xml
<FindDescendants extendedFamily="true">
  <ID>10.5240/F6C3-8904-A094-7EBC-9B5B-N</ID>
</FindDescendants>
```

The SDK only ever emits the attribute, so `extended_family=True` on
`query()`, `iter_query()`, `iter_query_ids()`, `graph_traversal()` and
`graph_traversal_xml()` is correct by construction. If you see this
symptom while using the SDK, check that you are on 1.3.0 or later —
earlier versions had no `extended_family` parameter at all.

Two further things about the attribute, both from the schema. It is
declared on only four request types, so the registry answers `Code 9`
if you put it anywhere else. The SDK raises `ValueError` for the
traversals that do not accept it rather than making the round trip.

| Accepts `extendedFamily` | Does not |
|---|---|
| `FindDescendants`, `GetChildren`, `GetLeafDescendants`, `Query` | `FindAncestors`, `GetParent`, `GetRemotestAncestor`, `GetDependents`, `GetSeriesAncestry`, `GetLightweightRelationships` |

The general lesson, worth carrying to any registry option: the
registry **ignores unknown URL query parameters rather than rejecting
them**. A misplaced option therefore fails silently on any endpoint
that takes its request in the body.

## A resolve returns fewer fields than expected

You may be resolving anonymously when authentication would return more,
or requesting a resolution type narrower than `Full`. Check your
`resolution_type` (see [Records and Metadata Blocks](records-and-metadata-blocks))
and whether the operation benefits from credentials.

## `EIDRSDKPolicyError` with `policy="doi_kernel_unavailable"`

You asked for the DOI kernel view (`resolution_type="doi"`, `"dk"`,
`"DOIKernel"`, or `ResolutionType.DOI_KERNEL`). Since SDK 1.3.1 the
SDK does not request it: the EIDR registry is replacing its DOI
resolution format, and the view returns in the SDK release that
supports the new one. Nothing was sent to the registry.

Use the `Full` view for the record, or `LinkedAlternateIDs` for the
identifiers with their URLs. Kernel XML you already hold still parses
with `KernelMetadata.from_xml()`. Catch it as `EIDRSDKPolicyError` and
check `exc.policy`, or as any `EIDRClientError`.

## `Code 1` on a `DOIKernel` or `LinkedAlternateIDs` resolve

Since SDK 1.3.1 the SDK does not request `DOIKernel` (see the entry
above), so this now applies to `LinkedAlternateIDs` and to hand-built
requests.

A registry-side fault on that particular record, not a problem with
your request. Some records carry an alternate-ID set large enough that
the registry cannot build these two derived views over it, and it
answers `Code 1` rather than a partial view.

Two things make it confusing. It is per-record, so the same view
works on the record beside it. And on at least one record it fails
for **authenticated** callers while succeeding **anonymously**, so
adding credentials makes it worse rather than better.

Verified on production 2026-09-12 against
`10.5240/FB0D-0A93-CAD6-8E8D-80C2-4` (147 alternate IDs), where both
views fail for any superparty user and succeed anonymously. The
request the SDK sends is byte-for-byte what a hand-built one sends.
Reported to registry engineering. Meanwhile, read `AlternateIDs`
instead of `LinkedAlternateIDs` where the linked view is not
essential, and retry anonymously if the record is public.

## The mirror feed skips transaction IDs

That's normal. Non-public transactions are omitted from the feed, so
gaps in transaction IDs are expected and need no special handling.
Resume from the last ID you processed plus one. See
[Consuming the Transaction Feed](mirror-transaction-feed).

## Related

- [Error Handling](error-handling)
- [Tracing and Support Diagnostics](tracing-and-support)
- [Installing the SDK](install-the-sdk)

## Reference

- [Client Method Reference](client-method-reference)

{include: inc-support-footer}
