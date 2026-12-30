# Architecture and comparison semantics

```mermaid
flowchart TD
    X["Trusted Python script"] --> Y["Fingerprint and profile"]
    Y --> W
    O["Two OTLP/JSON exports"] --> D
    S["SDK / optional ASGI wrapper"] --> T["Context-local run + parent"]
    T --> W["Snapshot and append to private temporary file"]
    W --> V["Validate identities, totals and DAG"]
    V --> J["Atomic rename to .jsonl"]
    J --> C["Catalog: bounded footer index"]
    C --> D["Selected runs: full read + validation"]
    D --> A["Align by node_id"]
    A --> G["Direct parents + edge sets + source changes"]
    A --> I["JSON Pointer + line diff"]
    A --> L["Exact threshold checks"]
    G & I & L --> R["Status, reason list and diagnostic leads"]
    D --> P["Case cohorts"]
    P & R --> U["CLI or local dashboard"]
```

## Data model

Each line follows [schema.json](schema.json), a JSON Schema 2020-12 definition for individual records. UTF-8, no duplicate keys, nonfinite numbers, or blank lines. Each file contains zero or more nodes in any order, then one required `run_end`. All rows agree on schema version, run ID, version and case ID. Timestamps include a UTC offset; node timing uses a monotonic clock. The SDK stores a temporary file until final validation and atomic publication. Atomic visibility does not guarantee durability after power loss.

Runtime checks also enforce graph invariants and numeric bounds. A single run may have multiple roots. Parent and additional dependencies form an unordered, unique set of direct predecessors. Node names are labels; a changed ID is not matched by name, position or value. Never assume that a skipped node was deleted from source code.

## Python edit loop

```mermaid
flowchart LR
    A["Entrypoint and local imports"] --> B["AST + line fingerprints"]
    B --> C["Fresh child on save"]
    C --> D["Main-thread Python events"]
    D --> E["Profiles and source_index"]
    E --> F["Atomic run"]
    F --> G["Newest two records for case"]
    G --> H["Dashboard refresh"]
```

The watcher runs from the CLI only. It polls a set of indexed source paths, debounces writes, starts one child at a time and updates a revision counter after each attempt. Following a revision is independent of executing the next one. The browser polls status; it cannot submit a command. A failed parse or a changed file during execution will not publish the attempted trace. Program failures can produce a completed trace marked `error`.

A static pass resolves imports under the project root and names functions by relative path and lexical name, not absolute line number. Repeated definitions get ordinal suffixes. The index records token fingerprints (notably including indentation depth and literals) by line, and groups them by symbol. Blank lines, comments and many cosmetic edits are intentionally invisible. Moving or renaming a symbol can yield delete + add. Generated code, dynamic imports, import aliases resolved by custom loaders, changes to inputs, and changes to the interpreter or environment are not a source index. Compare the same interpreter and configuration on both sides. Removing an import can remove a file from the index without deleting it from disk.

The runner aggregates active frames under one node per symbol. Re-entering a suspended coroutine is not a new invocation. Synchronous blocking counts as active time. The profiler subtracts measured callback time, but event dispatch and altered execution overhead remain. A node's billed inclusive time counts only its outermost recursion depth. Caller counts retain recursive back edges even when drawing them would violate the DAG. Ordering into a DAG is for visualization, not a full event log.

| JSONL extension | Interpretation |
|---|---|
| `profile.file`, `line`, `end_line`, `code_hash` | Relative location and token fingerprint, independent of the stable ID |
| `calls`, `self_ms`, `mean_ms`, `max_ms`, `max_call` | Count, exclusive time, mean active inclusive time/call, maximum and its 1-based ordinal |
| `call_us`, `intervals` | Up to 128 active invocation durations in entry order, and independently up to 128 outer segments `[start_us, duration_us]` |
| `line_metrics` | Tuples `[line, hits, self_us]`; absent observations are different from zero elapsed microseconds |
| `callers`, `io_count` | Direct caller ID → count; number of argument/return pairs kept. One pair is unwrapped, multiple pairs form arrays. A comparison with multiple samples wraps a single sample on the other side. |
| `source_index` | On the entry node: symbols, including cold functions. Each symbol has `lines` of `[number, fingerprint, optional text]`. No text unless requested. |

When both indexes exist the engine diffs per-symbol line fingerprints. The `code_changes` array is separate from the executed node union, so cold edits cannot invent a duration. For changed target lines `hit_after=null` means an executed function without line measurements, `[]` means no matching event, and an array lists actual matches. The `uncovered` policy skips deletions; it flags absent target execution or missed changed lines with known line data. This is not branch coverage.

## Comparison acceptance matrix

One stable ID, matched case, equivalent recorded inputs and successful outputs unless noted. Threshold 20%, floor 0 ms. The API keeps **all** reasons as well as a single display state.

| Base → target | Expected result |
|---|---|
| 100 → 100 ms, identical fields | `unchanged`, `exact_match=true`, 0 ms, 0% |
| 100 → 120 ms | `unchanged`, `exact_match=false`; equality at the boundary does not trigger |
| 100 → 120.001 ms | `changed`, `latency_regressed`, +20.001 ms, +20.001% |
| 0.02 → 0.04 ms with 1 ms floor | +100% displayed, no regression |
| 0 → 1 ms | `from_zero`, percentage null, regression under default floor |
| Output field 1 → 2 | `changed`, `output_changed`, one replacement at that field |
| Object key order only | no I/O edits |
| Missing → success / success → missing | `added` / `removed`, no paired delta |
| Missing → failed | `error`, reasons `node_added` and `execution_error` |
| Failed → success | `changed`, `recovered`; no normal output comparison |
| Parent A → B | `parents_changed`, remove A edge, add B edge |
| Either side metadata only | no scored I/O, `LIMITED_CAPTURE`, no exact-match claim |
| Edited helper never called | source edit only, no invented timing, `uncovered` fails |
| Edited 2 lines; only 1 emits a line event | `1/2 lines hit`; `uncovered` fails |
| Duplicate ID / unknown dependency / cycle in one run | Reject with `DUPLICATE_NODE_ID` / `MISSING_PARENT` / `CYCLE` |

See [engine tests](../tests/engine/test_status.py) and [edit loop tests](../tests/integration/test_edit_loop.py) for executable criteria.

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

The engine accepts plain `{"nodes":[...],"meta":{...}}` objects. `compare` never changes them. Treat returned nested records as read-only. Human CI summaries omit payloads. The ASGI integration is optional and imports no framework. The loopback dashboard consumes the Python engine output. The downloadable HTML uses a separate browser comparator, bundled UI assets, and no API calls. Tests compare complete reports on the three public demo pairs. Text or token matching in ambiguous long repeated sequences can differ between runtimes; Python is the reference for CI. The gateway demo adds synthetic historical samples in memory; the electricity demo ships two measured executions with fixed display metadata.

## 中文要点

- 根节点允许多个；父级是直接依赖集合，不把整个祖先链塞进 ID。新增、跳过与报错分别记录，主状态按优先级唯一选取。
- 相同输入但输出不同是排查线索，不代表已排除外部依赖、随机性或未采集的状态。上下游同时漂移也不自动等于因果关系。
- 调用时间包含嵌套开销，禁止对各节点简单求和。分位数是描述统计，不等同于置信结论；应先核对样本数与错误数。
- JSONL 行级规范之外，还要检查同一运行的元数据一致性、重复 ID、悬空父级、环和尾行计数。
