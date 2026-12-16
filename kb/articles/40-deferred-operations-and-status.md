# Deferred Operations and Status Polling

> **Path:** both   **Audience:** Anyone submitting writes asynchronously and tracking their outcome.

Most writes are asynchronous by default: the registry accepts your
submission and hands back a **token** you use to track the outcome.
This article covers tokens, polling and waiting, the sync-under-load
fallback, and looking up operation status.

## Why deferred

The registry processes writes asynchronously so it can run
de-duplication and other work without making you block. `register()`,
`modify()`, `promote()`, `delete()`, `alias()`, and the relationship
operations all return a `Token` by default:

```python
from eidr import Client, Credentials

with Client("sandbox2", Credentials.load()) as client:
    token = client.register(record)
```

## Getting the result

A `Token` gives you several ways to reach the outcome:

```python
# Block until the operation completes (or the timeout runs out)
status = token.wait(timeout=300)   # SUCCESS or FAILURE; raises EIDRTimeoutError if still pending

# Or poll once for current status without blocking
status = token.poll()

# The resulting record's ID, once complete
new_id = token.result_id()

# A structured view of a completed (or partially-completed) operation
op = token.operation_result()
```

`operation_result()` returns an `OperationResult` — a uniform view
that works the same whether the write completed synchronously or
asynchronously, so calling code doesn't have to distinguish the two.

## Reading the verdict: success, failure, or not yet

`poll()` returns a `TokenStatus` with exactly three values, and you
should treat them as a genuine three-way outcome:

| `TokenStatus` | Meaning | What to do |
|---------------|---------|------------|
| `SUCCESS` | The operation completed and succeeded | Read the result / new ID |
| `FAILURE` | The registry reached a terminal verdict and rejected the operation | Read the reason and act; do not retry blindly |
| `PENDING` | No verdict yet (awaiting dedupe or review) | Poll again later |

```python
from eidr.client import TokenStatus

status = token.poll()
if status is TokenStatus.SUCCESS:
    new_id = token.result_id()
elif status is TokenStatus.FAILURE:
    ...   # rejected — see operation_statuses() below
else:  # PENDING
    ...   # not decided yet; poll again later
```

Do not collapse this to a two-way "done vs not done" check. A rejected
write is `FAILURE`, not `PENDING`, and treating a rejection as "still
pending" means you wait out a timeout instead of handling a verdict the
registry already gave you.

> **Version note:** reading a rejected write's verdict correctly
> requires **SDK 1.1.2 or later**. In earlier versions `poll()` /
> `operation_result()` reported a registry-rejected write (inner
> `OperationStatus` Code 4) as `PENDING`, so the rejection was
> invisible until the caller timed out. Pin `eidr>=1.1.2` if your code
> depends on distinguishing a rejected write from a slow one. See
> [Stability and Versioning](stability-and-versioning).

### The terminal states (SDK 1.2.0)

The verdict is decided by the registry's operation `Type`, not by the
numeric code and not by whether a token is present:

| Operation `Type` | Terminal? | `TokenStatus` |
|------------------|-----------|---------------|
| `success` | yes | `SUCCESS` |
| `duplicate` | yes | `SUCCESS` — de-duplication reached a verdict; the candidate records are on `operation_statuses()[i].duplicates`, each with `score`, `low_threshold`, `high_threshold` |
| `pending` | no | `PENDING` |
| `authorization error`, `validation error`, `other error` | yes | `FAILURE` |
| `rejected` | yes | `FAILURE` — including a write you cancelled with `cancel_tokens()` (`Details` reads `cancelled`) |
| anything else | no | `PENDING` (logged once) |

Before 1.2.0 a `rejected` or `duplicate` operation stayed `PENDING`
until your timeout. What a duplicate *means* for your workflow is your
decision; the SDK reports it as a finished operation with candidates.

## Why a write failed: `operation_statuses()`

`FAILURE` alone tells you *that* a write was rejected, not *why*.
`operation_statuses()` returns the per-operation verdicts from the last
poll — each an `OperationStatusEntry` carrying a `status_code`, a
`status_type`, and a `details` string. `details` is frequently the only
field that names the offending value (for example, which Alternate ID
collided), so it's the difference between an actionable report and
"something broke":

```python
if token.poll() is TokenStatus.FAILURE:
    for op in token.operation_statuses():
        if op.status_code:
            print(f"rejected: {op.status_type} — {op.details}")
```

It returns an empty list only when the token has never been polled. An
operation without a verdict yet appears with `status_type` `pending`;
read that as "ask again later," never as either outcome.

## Bounded waiting

To wait but not forever, pass `wait_timeout` on the original call:

```python
result = client.register(record, wait_timeout=30)   # wait up to 30s
```

If the registration succeeds in that time, you get the registered
record. Otherwise you get the token, and it may already have a verdict:
still pending at the deadline, rejected, or a success without a record
(a duplicate). Check `token.status` before polling it again. The last
poll is made at the deadline, so the call can overrun `wait_timeout` by
one status round trip.

## Immediate writes and the sync-under-load fallback

Passing `immediate=True` asks the registry to process the write
synchronously and return the record directly. Under load, though, the
registry may **deflect** an immediate write to asynchronous handling.
You then get a `Token` instead of the record, so code that uses
`immediate=True` must handle both:

```python
from eidr.client import Token

result = client.register(record, immediate=True)
if isinstance(result, Token):          # deflected: poll it like any deferred write
    result.wait(timeout=300)
    result = result.operation_result()
```

## Looking up status later

If you have a token string from an earlier submission, look it up, or
rebuild the `Token` and poll it:

```python
response = client.status_lookup(token_string)

token = Token(value=token_string)
token.attach(client)
token.wait(timeout=60)
```

To review many operations — everything under a token, everything a user
submitted, or everything your Party submitted — use the auto-paging
status iterators:

```python
for entry in client.iter_status_by_token(token_string):
    print(entry)

for entry in client.iter_status_by_user("10.5238/your-user", status="rejected"):
    print(entry)

for entry in client.iter_status_by_registrant("10.5237/your-party", status="pending"):
    print(entry)
```

All three page automatically. `iter_status_by_user` and
`iter_status_by_registrant` also accept `status`, `after`, and `before`
filters (`before` needs `after`). `status` takes the registry's
operation-status values: `success`, `duplicate`, `pending`,
`authorization error`, `validation error`, `other error`, and
`rejected`.

### Reading a whole page at once

`status_lookup()`, `status_lookup_by_user()`, and
`status_lookup_by_registrant()` return the parsed response envelope. When you want the page as a typed object — for a report, a
dashboard, or a tool that renders the whole listing rather than
walking it — pass it through `parse_status_page()`:

```python
from eidr.client import parse_status_page

page = parse_status_page(client.status_lookup_by_user("10.5238/your-user"))
print(page.total_matches, "operations;", len(page.pending), "still running")
for entry in page:
    print(entry.token, entry.status_type, entry.resulting_id)
```

A `StatusPage` carries the request the registry echoed back
(`page.request`), the page counters, the continuation token, the batch
verdict when the token is a batch, and the entries. Three properties
save the usual arithmetic:

| Property | Answers |
|----------|---------|
| `has_more_pages` | Is there another page after this one? |
| `all_terminal` | Has every operation on this page reached a verdict? |
| `pending` | Which ones have not? |

One note for anything that renders these into text. `status_code` and
`details_code` are `int | None`, and `status_type` and `details` are
`str | None`. `None` means the registry did not send the element, which
is not the same as sending it empty. A report that wants a blank cell
should convert at the edge, because `str(None)` renders as `"None"`.

`has_more_pages` uses the echoed page number and size rather than the
number of results on the page. A last page is short by definition, so
comparing its size to the total would send you round for a page that
does not exist.

## Uncertain writes

If a connection drops after a write is sent but before its outcome is
known, the SDK raises `EIDRUncertainWriteError`. Do not blindly retry —
check registry state first (resolve the record, or look up the status
token) to see whether the write landed. See [Error Handling](error-handling).

## Cancelling a pending operation

`cancel_tokens()` (SDK 1.2.0) cancels operations that have not yet
reached de-duplication. It accepts operation tokens, batch tokens,
and your own user tokens, and answers with a `CancellationResult`:

```python
result = client.cancel_tokens([token.value])
print(result.cancelled, result.not_cancelled)
```

Nothing in `cancelled` means the operation was already past
de-duplication, already terminal, unknown, or not your party's to
cancel; the registry does not say which. A cancelled operation then
reads `rejected` / `cancelled` — a terminal `FAILURE`.

## Correlating with your own tokens

Every content write accepts `request_token=` and `operation_token=`
(SDK 1.2.0): caller-defined strings that go on the wire as `userToken`
and that the registry accepts wherever a system token is accepted,
including `status_lookup()` and `cancel_tokens()`. Rules: non-empty,
no whitespace, not 19 characters long (a system token's length), and
unique within your party.

## Batch writes

A `<Request>` can carry up to 100 operations of one type
(`MAX_BATCH_OPERATIONS`); every batch is asynchronous. The batch
methods — `register_batch`, `modify_batch`, `delete_batch`,
`promote_batch`, `alias_batch`, `add_relationship_batch`,
`remove_relationship_batch`, `replace_relationship_batch`, and the
escape hatch `submit_batch` — return a `BatchToken`, a `Token` that
polls the whole batch:

```python
batch = client.register_batch(records, operation_tokens=my_ids)
batch.wait(timeout=300)            # every operation terminal, or the batch invalid
batch.operation_tokens()           # system tokens, submission order
for result in batch.operation_results():   # one OperationResult per operation
    print(result.user_token, result.status, result.id, result.details)
```

`batch_poll()` returns the `BatchPoll` (the registry's `BatchStatus` —
`batch received`, `batch queued`, or `invalid batch` — plus every operation's entry across
all pages); `cancel()` cancels the whole batch. An `invalid batch`
(for example duplicate user tokens or mixed operation types) is a
terminal failure of every operation. The SDK never splits a batch:
slice your input into runs of at most 100 yourself. Party and service
writes have no batch form.

## Prerequisites

- [Registering Content Records](registering-content)

## Next steps

- [Modifying Records](modifying-records)

## Related

- [Promoting, Deleting, and Aliasing](promote-delete-alias)
- [Async Usage](async-usage)

## Reference

- [Client Method Reference](client-method-reference)
- [Error Handling](error-handling)

{include: inc-support-footer}
