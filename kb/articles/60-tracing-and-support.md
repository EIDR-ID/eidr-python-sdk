# Tracing and Support Diagnostics

> **Path:** both   **Audience:** Anyone debugging SDK behavior or preparing a diagnostic for EIDR support.

The SDK has a built-in tracing facility that captures the HTTP requests
and responses it makes, with sensitive data redacted. Use it to debug
your own code and to produce a reproducible diagnostic when you need
EIDR's help.

## Attaching a trace sink

Pass a `TraceSink` when constructing a client. The SDK ships three:

```python
from eidr import Client, Credentials
from eidr.client import ListSink, FileSink, LoggerSink

# Capture into a list in memory
sink = ListSink()
with Client("sandbox2", Credentials.load(), tracing=sink) as client:
    client.resolve("10.5240/7791-8534-2C23-9030-8610-5")

for record in sink.records:
    print(record.method, record.url, record.response_status)
```

- **`ListSink`** — collect trace records in memory for inspection.
- **`FileSink`** — write traces to a file (a good format for sharing).
- **`LoggerSink`** — route traces through Python's logging.

## What a trace record holds

Each `TraceRecord` captures the method, URL, request and response
headers (as lists of name/value pairs), bodies (subject to size and
redaction settings), the response status, timing, and any exception.

## Redaction is automatic

Sensitive headers — Authorization, cookies, and similar — are redacted
**at capture time**: the trace shows `<REDACTED>` in place of the
value, so your password shadow never lands in a trace file. A
`password=` URL parameter is redacted too.

**Request and response bodies are kept as they are** unless you set
`TransportConfig(trace_redact_bodies=True)`; `trace_max_body_chars`
(default 100000) caps their length. A body can carry a secret:
`create_party` sends the new Party's password in its request body.

## Producing a support bundle

When you need EIDR to reproduce an issue:

1. Attach a `FileSink` to the client.
2. Reproduce the failing operation.
3. Send EIDR the trace file. Headers and URL passwords are already
   redacted; bodies are not, so review them, or set
   `trace_redact_bodies=True`, if they could hold anything sensitive.

```python
from eidr.client import FileSink

sink = FileSink("eidr-trace.log")
with Client("sandbox2", Credentials.load(), tracing=sink) as client:
    ...   # reproduce the problem
```

## Related

- [Error Handling](error-handling)
- [Troubleshooting](troubleshooting)

## Reference

- [Client Method Reference](client-method-reference)

{include: inc-support-footer}
