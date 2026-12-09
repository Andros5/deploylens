# Rules

Every rule is a pure function of the snapshot. Thresholds live in one place,
`deploylens.analysis.rules.base.Thresholds`, and the table below lists their defaults.
Severity for performance rules comes from **impact**, the shape's share of all captured
query time: critical when impact ≥ 40% and P95 ≥ 500 ms, high from 25%, medium from 5%,
low below that.

| Threshold | Default | Used by |
|---|---|---|
| `min_docs_examined` | 1,000 per execution | DL001, DL002, DL003, DL006 |
| `min_waste_ratio` | 10 examined per returned | DL001, DL002 |
| `min_plan_share` | 50% of executions | DL001, DL002 |
| `min_sort_share` / `min_sort_docs` | 50% / 100 | DL003 |
| `array_p95_warn` / `array_max_warn` / `array_max_high` | 500 / 1,000 / 10,000 elements | DL008 |
| `doc_avg_warn_bytes` / `doc_p95_warn_bytes` / `doc_max_high_bytes` | 256 KB / 1 MB / 8 MB | DL009 |
| `insert_share_hotspot` / `min_inserts_hotspot` | 30% of operations / 50 inserts | DL010 |

## DL001 Collection scan on a frequent query
A shape whose dominant plan is `COLLSCAN`, examining at least `min_docs_examined`
documents per execution, with at least `min_waste_ratio` examined per returned. Grouping
pipelines (`$group`, `$count`, `$bucket`, `$facet`, ...) skip the waste check, because
reading many documents to return few is their purpose. A shape with no filter and no sort
(a count of everything, a `$group` with no leading `$match`) is not reported: no index makes
it cheaper. A `$lookup` whose examined documents are mostly in the foreign collection is left
to DL007.
**Fix:** an index in ESR order (below). Verifiable.

## DL002 Index examines far more than it returns
An `IXSCAN` plan whose keys or documents examined per returned exceed `min_waste_ratio`.
Collection scans and grouping pipelines are left to DL001, and a `$lookup` whose examined
entries belong to the foreign collection is left to DL007.
**Fix:** an ESR index that also bounds the extra predicates. Verifiable.

## DL003 Blocking in-memory sort
At least `min_sort_share` of executions have a `SORT` stage and examine at least
`min_sort_docs`. "Examined" means the larger of keys and documents, because when the index
supplies the filter but not the order, the sort reads index keys. Only sorts an index can
provide are reported: a find's sort, or a `$sort` directly after the leading `$match`. A
sort on a computed value (text score, `$group` output) or inside a `$lookup` is reported
only when it spills to disk.
**Fix:** an index whose keys provide the sort after the equality fields. Verifiable.

## DL004 Redundant prefix index
Index A is a strict prefix of index B, with the same directions. Some indexes are never
called redundant because their options give them a job beyond lookups: `_id`, unique,
sparse, partial, TTL, collation, hidden, and text, hashed or geo.
**Fix:** hide A, watch, then drop it. Verified when, with A hidden, every captured read on
the collection keeps the same winning plan and examined counts. Otherwise the P95 change
must stay under +10% with 95% confidence.

## DL005 Unused index
`$indexStats.accesses.ops == 0` on a collection that did receive operations during the
capture. Indexes already reported as redundant (DL004) are skipped, and so are the indexes
DL004 never calls redundant (`_id`, unique, sparse, partial, TTL, collation, text, hashed,
geo): they often serve a rare feature that a short capture does not see.
**Fix:** hide, then drop. Verified as in DL004.

## DL006 Unanchored or case-insensitive regex
A regex predicate that cannot use tight index bounds, examining at least
`min_docs_examined` per execution. Unanchored means no `^` or `\A`; case-insensitive means
`$options: "i"` or the `i` flag.
**Fix (advisory):** anchor prefixes, use a case-insensitive collation index, or use full-text
search.

## DL007 `$lookup` without an index on the foreign field
A pipeline `$lookup` whose foreign collection has no index starting with the join field.
The join field is `foreignField`, or, for a correlated sub-pipeline (`let` and
`pipeline`), each field its leading `$match: {$expr: {$eq: ["$field", "$$var"]}}` compares
with a `let` variable (MongoDB can use an index there since 5.0).
**Fix:** `{ foreignField: 1 }` on the foreign collection; for a sub-pipeline, the joined
fields followed by a `$sort` that directly follows the match, so the joined documents also
come back in order. Verifiable: the shadow copies both collections.

## DL008 Unbounded array growth
From the schema sample: an array field whose P95 length ≥ 500 or max ≥ 1,000 (high at
10,000).
**Fix (advisory):** bucket or reference pattern.

## DL009 Oversized documents
From the schema sample: average size ≥ 256 KB or P95 ≥ 1 MB (high when max ≥ 8 MB, close to
the 16 MB limit).
**Fix (advisory):** split rarely read data into its own collection.

## DL010 Monotonically increasing key
A collection with at least 30% of captured operations being inserts (at least 50), and a
field (`_id` ObjectId, timestamp, counter) that only increases in natural order (200 newest
documents checked).
**Fix (advisory):** if sharded, never use that field alone as a ranged shard key. Use a
hashed key or a compound key that starts with a high-cardinality field.

## ESR index construction
Predicates are taken from the top-level filter, flattening `$and`. For an aggregation they
come from a leading `$match`, with a `$sort` directly after it.

- **Equality:** scalars, `$eq`, `$in` (unless the query sorts and the list has more than 200
  values, in which case MongoDB cannot merge-sort it and it behaves like a range),
  `$elemMatch`.
- **Sort:** the requested sort, in order and with its directions.
- **Range:** `$gt/$gte/$lt/$lte`, `$ne`, `$nin`, `$regex`, `$exists`, `$type`, `$mod`, `$not`.
- **Unindexable:** `$or`, `$nor`, `$where`, `$expr`, `$text`, `$jsonSchema`. These make the
  shape advisory.

The key is equality fields, then sort fields, then range fields. When a sort and a selective
range both exist, the ERS order (equality, range, sort) is also offered, and the verifier
measures both and keeps the faster one. A recommendation is dropped when an existing index
already has the keys as a prefix (or with all directions flipped).
