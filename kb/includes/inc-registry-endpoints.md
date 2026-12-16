<!-- INCLUDE FRAGMENT: inc-registry-endpoints
     Single source of truth for registry names and endpoints.
     Included by: registries-and-environments, install-the-sdk,
     credentials-and-auth. -->

The SDK ships constants for the EIDR environments. Pass a name string
(case-insensitive; `prod`, `sandbox`, `sb1`, and `sb2` also work), the
constant, or a full URL to any client.

| Name | Constant | Host | Writable | Use for |
|------|----------|------|----------|---------|
| `production` | `registries.PRODUCTION` | `registry1.eidr.org` | Yes | Live registrations and modifications. |
| `sandbox1` | `registries.SANDBOX1` | `sandbox1.eidr.org` | Yes | Integration testing. |
| `sandbox2` | `registries.SANDBOX2` | `sandbox2.eidr.org` | Yes | Integration testing (second sandbox). |
| `resolve` | `registries.RESOLVE` | `resolve.eidr.org` | No | Fast anonymous reads and the production mirror feed. |
| `sandbox2_mirror` | `registries.SANDBOX2_MIRROR` | `sandbox2-mirror.eidr.org` | No | Read-only mirror of Sandbox 2. |

```python
from eidr import Client, registries

client = Client("sandbox2", creds)                 # by name
client = Client(registries.PRODUCTION, creds)      # by constant
client = Client("https://sandbox2.eidr.org/EIDR", creds)  # by URL
```

A URL that names one of these endpoints becomes that registry, with or
without the default `:443` and regardless of case or a trailing slash,
so `https://resolve.eidr.org/EIDR` keeps the read-only protection for
`resolve`. Any other URL is treated as a custom, writable endpoint.

**`resolve` is read-only.** It serves anonymous resolves and the pull
mirror feed, but rejects write operations. Always test writes against
a sandbox before production. Each sandbox has its own separate mirror
feed service.
