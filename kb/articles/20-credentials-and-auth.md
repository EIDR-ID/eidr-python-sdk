# Credentials and Authentication

> **Path:** both   **Audience:** Anyone who needs to authenticate for writes or non-public reads.

Reads against `resolve` are anonymous, but writes — and the pull mirror
feed — require credentials. This article covers how EIDR
authentication works, how the SDK finds your credentials, and how to
keep them safe.

## How EIDR authentication works

{include: inc-auth-header-formula}

You never build this header yourself. You give the SDK your User ID,
Party ID, and plaintext password (via `Credentials`), and it computes
the shadow and attaches the header on every authenticated request.

## Where the SDK looks for credentials

{include: inc-credential-sources}

## The quickest path

For a quick script, environment variables are simplest:

```bash
export EIDR_USER_ID=10.5238/your-user
export EIDR_PARTY_ID=10.5237/YOUR-PARTY
export EIDR_PASSWORD=your-password
```

```python
from eidr import Client, Credentials

with Client("sandbox2", Credentials.load()) as client:
    ...   # authenticated
```

For anything recurring, the standard EIDR XML config file (shared with
the Java and .NET tools) or a secret store is better than re-exporting
variables.

## Security

- **Never commit credentials.** Keep config files and `.secrets.json`
  out of source control (add them to `.gitignore`).
- **Prefer a secret store or environment variables in CI**, not files
  checked into a repo.
- **The password shadow is not encryption.** It's a one-way hash that
  keeps the plaintext off the wire, but treat the plaintext password
  as a secret regardless.
- **Rotate on exposure.** If a password lands anywhere it shouldn't
  (a log, a chat, a screenshot), rotate it in the registry and update
  your config.

## Verifying your credentials load

A quick check that the SDK finds and parses your credentials:

```python
from eidr import Credentials

creds = Credentials.load()
print("loaded user:", creds.user_id)   # prints your User ID, not the password
```

If this raises `EIDRCredentialsNotFoundError`, no source yielded a
complete set — see the source list above and
[Troubleshooting](troubleshooting).

## Managing your own account

Three calls work on your own account with ordinary credentials. All
arrived in SDK 1.3.0.

Change your password, for example after an exposure:

```python
client.change_user_password(creds.user_id, "a-new-strong-password")
```

Passwords must be 6 to 32 characters. The SDK does not check the
length, so the registry rejects one outside that range. The new password travels in the request URL. The SDK
URL-encodes it and redacts it from trace records, but treat the URL as
sensitive. Update your config afterwards, or the next client you build
will fail to authenticate.

Check a password without making a request that needs it:

```python
result = client.validate_credentials(creds.party_id, creds.user_id, candidate_password)
if result:                      # CredentialValidation is truthy when valid
    print("valid")
else:
    print("not valid:", result.code, result.type)
```

`validate_credentials` **answers rather than raising**: an invalid
password is the question, not an error. A valid set answers code 15
and an invalid one 16 or 17, verified against sandbox2.

`resolve_user(user_id)` returns your User record as a `UserRecord`. It
holds personal data, so treat it accordingly.

## Next steps

- [Registering Content Records](registering-content)
- [Your First Resolve](your-first-resolve)

## Related

- [Read-Only vs Write Access](read-only-vs-write)
- [Registries and Environments](registries-and-environments)

## Reference

- [Error Handling](error-handling)
- [Troubleshooting](troubleshooting)

{include: inc-support-footer}
