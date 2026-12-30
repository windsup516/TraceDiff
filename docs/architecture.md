# Architecture and comparison semantics

```mermaid
flowchart TD
    S["SDK / optional ASGI wrapper"] --> T["Context-local run + parent"]
    T --> W["Snapshot and append to private temporary file"]
    W --> V["Validate identities, totals and DAG"]
    V --> J["Atomic rename to .jsonl"]
    J --> C["Catalog: bounded footer index"]
    C --> D["Selected runs: full read + validation"]
    D --> A["Align by node_id"]
    A --> G["Direct parents + edge sets"]
    A --> I["JSON Pointer + line diff"]
    A --> L["Exact threshold checks"]
    G & I & L --> R["Status, reason list and diagnostic leads"]
    D --> P["Case cohorts"]
    P & R --> U["CLI or local dashboard"]
```

## Data model

Each line follows [schema.json](schema.json), a JSON Schema 2020-12 definition for individual records. UTF-8, no duplicate keys, nonfinite numbers, or blank lines. Each file contains zero or more nodes in completion order, then one required `run_end`. All rows agree on schema version, run ID, version and case ID. Timestamps include a UTC offset; node timing uses a monotonic clock. The SDK stores a temporary file until final validation and atomic publication. Atomic visibility does not guarantee durability after power loss.

Runtime checks also enforce graph invariants and numeric bounds. A single run may have multiple roots. Parent and additional dependencies form an unordered, unique set of direct predecessors. Node names are labels; a changed ID is not matched by name, position or value. Never assume that a skipped node was deleted from source code.

## Determinism

- Align on the union of stable node IDs. Sort nodes and edges by ID and pairs of IDs. No UUID, wall-clock or filesystem call occurs inside the diff engine.
- Target missing → removed. Target failed → error. Base missing → added. Otherwise a change reason means changed; remaining rows are unchanged. Reasons are independent, so a failing newly inserted step is red with both facts present.
- Compare direct predecessors, not ancestors. An inserted gateway changes its immediate downstream node, not every descendant. Show target edges first when the union contains a cycle. Add old edges in sorted order if they preserve acyclicity. Other edges have `layout=false`, remain in the report, and appear in the base view.
- Compare JSON objects regardless of key order. Arrays are ordered and compared by index. Missing differs from null, booleans differ from numbers, numeric 1 equals 1.0. Operations describe edits relative to the original, not a sequential RFC 6902 patch. Line ranges are zero-based and half-open. Whitespace and line endings matter.
- Failed results are not scored as normal output drift. Metadata-only runs have no comparable IO. A masked input cannot support an identical-input lead. Hiding a field never removes it from the raw report.
- `exact_match` concerns scored business fields and equal latency, not run IDs, timestamps, absolute start offsets or tags. Green also covers ignored edits and sub-threshold timing changes; review capture warnings.
- `delta_ms = target - base`; percentage uses base as denominator. A change from 0 to a positive value has `delta_pct=null` and trend `from_zero`. Two zeros yield 0%. An unpaired node has no delta. An absolute floor also applies to changes from zero.
- Wall time is independent of child sums. Overlapping spans, Python execution, scheduling and instrumentation affect the total. Largest absolute node regression is a lead, not exclusive-time attribution.
- Cohorts use nearest rank: the sorted element at one-based index `ceil(p × n)`. A missing node does not contribute zeroes. If both cohorts contain observations but one is too small, no stable regression is asserted.
- The same-input diagnostic uses visible recorded inputs, not hidden state, environment variables, model randomness or network responses. Direct-parent drift is correlation, not proof of propagation.

## Runtime boundaries

The engine accepts plain `{"nodes":[...],"meta":{...}}` objects. `compare` never changes them. Treat returned nested records as read-only. Human CI summaries omit payloads. The ASGI integration is optional and imports no framework. The dashboard consumes the same engine output as the CLI. File comparisons run locally; the UI uses local assets only. The demo adds deterministic synthetic historical samples in memory for its trends view.

## 中文要点

- 根节点允许多个；父级是直接依赖集合，不把整个祖先链塞进 ID。新增、跳过与报错分别记录，主状态按优先级唯一选取。
- 相同输入但输出不同是排查线索，不代表已排除外部依赖、随机性或未采集的状态。上下游同时漂移也不自动等于因果关系。
- 调用时间包含嵌套开销，禁止对各节点简单求和。分位数是描述统计，不等同于置信结论；应先核对样本数与错误数。
- JSONL 行级规范之外，还要检查同一运行的元数据一致性、重复 ID、悬空父级、环和尾行计数。
