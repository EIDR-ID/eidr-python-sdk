<!-- INCLUDE FRAGMENT: inc-credential-sources
     Single source of truth for how the SDK finds credentials.
     Included by: credentials-and-auth, quick-start-python-dev,
     troubleshooting. -->

`Credentials.load()` knows four sources:

1. **Environment variables** — `EIDR_USER_ID`, `EIDR_PARTY_ID`,
   `EIDR_PASSWORD` (and optionally `EIDR_BASE_URL`).
2. **EIDR XML config file** — the path in `EIDR_CONFIG_FILE`, then
   the default search paths `~/.eidr/eidr.xml`, `~/.eidr.xml`,
   `./eidr.xml`. This is the standard EIDR tools config format,
   shared with the Java and .NET SDKs.
3. **Local JSON file** — `~/.eidr/secrets.json`, then `./.secrets.json`.
4. **AWS Secrets Manager** — when `boto3` is importable and a secret
   name has been supplied through `EIDR_AWS_SECRET`
   (requires the `[aws]` extra).

**It is not a fallback chain, and there is no "first one wins".**
`load()` probes all four and requires **exactly one** to yield a
complete set:

| Sources that yielded credentials | What happens |
|---|---|
| exactly one | those credentials are used |
| none | `EIDRCredentialsNotFoundError` |
| two or more | `EIDRCredentialAmbiguityError` |

A source that is only partly configured (for example `EIDR_USER_ID`
set without the others) raises `EIDRClientError` rather than counting
as none.

The design is deliberate. Two configured sources usually means the
caller believes they are using one of them, and silently picking a
winner is how a script written against a sandbox ends up writing to
production. The SDK refuses rather than guess.

To resolve an ambiguity, name the source you mean:

```bash
export EIDR_CREDENTIALS_SOURCE=env      # or xml, json, aws
```

With that set, `load()` uses only that source, and raises
`EIDRCredentialsNotFoundError` if it yields nothing. Setting it to any
other value raises `EIDRClientError`.

This matters most on AWS, where the runtime commonly has
`EIDR_USER_ID` set *and* a `.secrets.json` carried over from
development. Both are found, and the ambiguity error fires. Pin the
source in the deployment configuration — a Dockerfile, an ECS task
definition, or Lambda environment variables:

```
EIDR_CREDENTIALS_SOURCE=env
```

You can also bypass the search entirely, which is the clearest option
when a program knows where its credentials live:

```python
from eidr import Credentials

# Direct
creds = Credentials("10.5238/your-user", "10.5237/YOUR-PARTY", "your-password")

# From a named source
creds = Credentials.from_json("/path/to/.secrets.json")
creds = Credentials.from_eidr_xml("/path/to/eidr.xml")
creds = Credentials.from_env()
creds = Credentials.from_aws_secret("my/eidr/secret")   # needs [aws]
```

**Never commit credentials to source control.** Prefer a secret store
or environment variables in CI; keep local config files out of the
repository.
