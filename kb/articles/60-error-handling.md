# Error Handling

> **Path:** both   **Audience:** Anyone writing production code against the SDK.

The SDK raises a typed exception hierarchy rooted at `EIDRError`.
Catch the most specific class you can handle, and let the rest
propagate. Code paths may newly raise a *more specific* subclass in
future versions without that being a breaking change, so catching a
base class stays forward-compatible.

## The hierarchy

```
EIDRError                          # root; catch this to handle "anything EIDR"
├── EIDRClientError                # your side: bad input, config, policy
│   ├── EIDRIDFormatError          #   malformed EIDR ID (bad check digit, etc.)
│   ├── EIDRCredentialsNotFoundError
│   ├── EIDRCredentialAmbiguityError
│   ├── EIDRReadOnlyRegistryError  #   tried to write to `resolve`
│   ├── EIDRUnknownRegistryError   #   unknown registry name (also a KeyError)
│   └── EIDRSDKPolicyError         #   blocked by an SDK safety gate
├── EIDRCodecError                 # XML/JSON parse or serialization failure
├── EIDRTransportError             # network layer
│   ├── EIDRHTTPStatusError
│   └── EIDRTimeoutError
└── EIDRProtocolError              # the registry returned an error response
    ├── EIDRAuthenticationError    #   bad credentials (code 4)
    ├── EIDRAuthorizationError     #   not permitted / ACL (code 5)
    ├── EIDRNotFoundError          #   no such record
    ├── EIDRValidationError        #   payload rejected (e.g. code 9 syntax)
    ├── EIDRDuplicateError         #   dedupe found a match
    ├── EIDRRateLimitError         #   throttled (carries retry_after)
    ├── EIDRUncertainWriteError    #   write may or may not have landed
    └── EIDRRegistryError          #   other registry-side error
```

## The three families

- **`EIDRClientError`** means the problem is on your side and a retry
  won't help until you fix the input or configuration. Bad ID, missing
  credentials, writing to a read-only registry.
- **`EIDRTransportError`** means the network layer failed. Timeouts and
  HTTP-status errors live here; these are often worth retrying.
- **`EIDRProtocolError`** means the registry returned an error. The
  specific subclass tells you what kind. One exception:
  `EIDRValidationError` is also raised locally, before anything is
  sent, when you pass `validate=True`.
- **`EIDRCodecError`** means a body could not be parsed or serialized,
  for example malformed XML.

Argument mistakes (an unknown `resolution_type`, an empty password, an
option a method does not accept) raise plain `ValueError` or
`TypeError`, which `except EIDRError` does not catch.

## Handling patterns

Catch specifically:

```python
from eidr import Client, Credentials
from eidr.errors import (
    EIDRNotFoundError, EIDRDuplicateError,
    EIDRRateLimitError, EIDRAuthenticationError,
)

with Client("sandbox2", Credentials.load()) as client:
    try:
        record = client.resolve("10.5240/...")
    except EIDRNotFoundError:
        record = None  # expected "miss" — handle gracefully
    except EIDRAuthenticationError:
        raise  # config problem — surface it
```

Respect rate limits:

```python
import time
from eidr.errors import EIDRRateLimitError

while True:
    try:
        token = client.register(record)
        break
    except EIDRRateLimitError as exc:
        time.sleep(exc.retry_after or 30)   # no Retry-After: wait at least 30s
```

Handle a dedupe collision on an immediate write (on a deferred write a
duplicate is a verdict, not an exception; see below):

```python
from eidr.errors import EIDRDuplicateError

try:
    result = client.register(record, immediate=True)
except EIDRDuplicateError as exc:
    # A matching record already exists. Inspect the match and decide:
    # accept it, differentiate the record, or send to review.
    print("Matched existing record(s):", exc)
```

## Uncertain writes

`EIDRUncertainWriteError` is special: it means a write was sent but
the SDK could not confirm whether it landed (for example, a connection
dropped after the request but before the response). Do not blindly
retry — check the registry state first (resolve the record, or poll
the status token if you have one) before deciding.

## Deferred writes: verdict vs exception

Not every write failure arrives as a raised exception. A write
submitted with a token completes asynchronously, and its outcome is a
`TokenStatus` you read by polling — `SUCCESS`, `FAILURE`, or `PENDING` —
not an exception. A registry *rejection* of a deferred write surfaces
as `TokenStatus.FAILURE` (with the reason available via
`token.operation_statuses()`), whereas an immediate, synchronous write
that the registry refuses raises a protocol exception. A `duplicate`
verdict on a deferred write is `SUCCESS`, not `FAILURE`: read the
candidates from `token.operation_statuses()[i].duplicates`. So handle
both paths: catch exceptions for synchronous calls, and check the token
verdict for deferred ones. See
[Deferred Operations and Status Polling](deferred-operations-and-status).

Reading a rejected deferred write's verdict correctly requires SDK
1.1.2 or later; earlier versions reported it as `PENDING`.

## Registry status codes

Protocol errors correspond to the registry's numeric status codes
(4 = authentication, 5 = authorization, 9 = syntax, and so on). The
SDK maps these to the subclasses above so you rarely handle raw codes,
but the code is available on the exception for logging.

## Related

- [Troubleshooting](troubleshooting) — symptom-to-fix for common issues
- [Tracing and Support Diagnostics](tracing-and-support) — capturing a diagnostic
- [Deferred Operations and Status](deferred-operations-and-status) — the uncertain-write and token cases

## Reference

- [Client Method Reference](client-method-reference)

{include: inc-support-footer}
