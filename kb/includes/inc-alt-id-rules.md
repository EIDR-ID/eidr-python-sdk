<!-- INCLUDE FRAGMENT: inc-alt-id-rules
     Single source of truth for Alternate ID submission rules.
     Included by: working-with-alt-ids, modifying-records. -->

Alternate IDs let a record carry non-EIDR identifiers (a studio house
ID, an IMDb ID, a ShortDOI, and so on). When you
add or modify them, follow these rules or the registry rejects the
submission.

1. **Every Alternate ID needs a type.** The schema's base
   `alternateIDType` is abstract, so each entry must carry an
   `xsi:type` naming a concrete type — a standard registered type
   (`ShortDOI`, `IMDB`, `ISAN`, `EAN`, and others) or `Proprietary`
   with a `domain` attribute. In the SDK's record dict this is the
   `_xsi:type` key:

   ```python
   {"_xsi:type": "ShortDOI", "value": "10/abcd"}
   {"_xsi:type": "IMDB", "value": "tt0123456"}
   {"_xsi:type": "Proprietary", "_domain": "studio.com/HouseID", "value": "ABC-123"}
   ```

2. **Preserve system-generated IDs verbatim.** A record's modification
   base may include IDs the registry generated itself (for example, the
   record's own `ShortDOI`). Do not strip or rewrite them — they are
   valid to submit back, and the registry re-derives them anyway.

3. **Keep the namespace context intact.** The `xsi:type` value is a
   QName that resolves against the default namespace at the
   `AlternateID` element. When you edit through the SDK's record
   object, this is handled for you. The hazard is manipulating record
   XML by hand or by string surgery, which can break the namespace
   binding and produce a `Code 9` / `cvc-elt.4.2` rejection. Edit
   through `record.base["AlternateID"]`, not through raw XML strings.

The schema sets no limit on a Content record's Alternate IDs (a live
record in the SDK's test fixtures carries 18). Video Service records
allow at most ten.
