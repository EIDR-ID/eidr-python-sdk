<!-- INCLUDE FRAGMENT: inc-dedupe-modes
     Single source of truth for dedupe mode values.
     Included by: registering-content, modifying-records,
     promote-delete-alias. -->

De-duplication decides whether a submitted record collides with an
existing one. The `dedupe_mode` keyword controls how a match is
handled. Values (pass as `DedupeMode` enum members):

| Mode | Behavior on a match |
|------|--------------------|
| `normal` | Default. A clear match comes back as a `duplicate` verdict naming the existing record. A case automatic de-duplication cannot decide goes to EIDR operations for manual review, and the token stays pending until they do. |
| `manual` | Sends the record to manual review even when automatic de-duplication found a match. Use it when you believe the submission is unique despite a `duplicate` verdict. |

```python
from eidr.client import DedupeMode

token = client.register(record, dedupe_mode=DedupeMode.MANUAL)
```

Most registration uses the `normal` default. Pass a mode only on a
deferred write (the default `immediate=False`, or a batch method); the
registry rejects a `dedupe_mode` on an `immediate=True` write.

`register`, `modify`, `register_batch`, `modify_batch`, and
`promote_batch` take `dedupe_mode`. A batch method takes one mode for
every operation or a list with one per operation; `submit_batch` takes
`dedupe_modes=`, a list with one entry per operation. `promote`,
`delete`, `alias`, and the relationship writes do not take it.
