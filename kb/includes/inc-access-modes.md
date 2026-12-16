<!-- INCLUDE FRAGMENT: inc-access-modes
     Single source of truth for the SDK's three record representations.
     Included by: access-modes-xml-json-objects, resolving-records,
     mirror-transaction-feed, mirror-registry-dump. -->

Every record the SDK hands you is available in three interchangeable
representations. You pick whichever fits your task; they all describe
the same record.

| Mode | What you get | Use when |
|------|--------------|----------|
| **Typed object** | `ContentRecord` / `PartyRecord` / `ServiceRecord` with property accessors (`.id` on all three; `.resource_name` and `.base[...]` on `ContentRecord`) | You want to read or edit fields in Python. The default, most ergonomic mode. |
| **XML bytes** | The exact registry XML as `bytes` | You need to forward, store, or hash the wire form, or reproduce it byte-for-byte. |
| **JSON string** | The SDK's JSON encoding of the record: a faithful round trip of the XML, after the MovieLabs MDDF JSON conventions but not guaranteed to conform to the MDDF JSON Best Practice | You want to store or transmit JSON, or feed a JSON-consuming pipeline that reads the SDK's encoding. |

The typed object is the source of truth for edits: read a field from
`.base`, change it, and serialize back. XML and JSON are projections
of the same underlying data.

```python
record = client.resolve("10.5240/7791-8534-2C23-9030-8610-5")  # typed
raw    = client.resolve_xml("10.5240/7791-8534-2C23-9030-8610-5")  # bytes
js     = record.to_json()                                          # JSON string
```

The same three modes apply to registry-dump records and to Content
transactions from the pull mirror feed, so downstream code that
consumes records does not care which source they came from.
