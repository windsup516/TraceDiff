# Architecture and comparison semantics

```mermaid
flowchart TD
    X["Trusted Python script"] --> Y["Fingerprint and profile"]
    Y --> W
    Q["Local command"] --> Z["Direct child process · elapsed time + exit code"]
    Z --> W
    Z --> K["Optional stdout or explicit step events"]
    K --> W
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
    A --> M["Compare capture settings and runtime"]
    M --> L["Exact thresholds or unscored deltas"]
    G & I & L --> R["Status, reason list and diagnostic leads"]
    D --> P["Case cohorts"]
    P & R --> U["CLI or local dashboard"]
```

## Data model

Each line follows [schema.json](schema.json), a JSON Schema 2020-12 definition for individual records. UTF-8, no duplicate keys, nonfinite numbers, or blank lines. Each file contains zero or more nodes in any order, then one required `run_end`. All rows agree on schema version, run ID, version and case ID. Timestamps include a UTC offset; node timing uses a monotonic clock. The SDK stores a temporary file until final validation and atomic publication. Atomic visibility does not guarantee durability after power loss.

Runtime checks also enforce graph invariants and numeric bounds. A single run may have multiple roots. Parent and additional dependencies form an unordered, unique set of direct predecessors. Node names are labels; a changed ID is not matched by name, position or value. Never assume that a skipped node was deleted from source code. The OTLP adapter is the exception for provisional importer-generated IDs; it resolves repeated spans before ordinary node comparison. Hand-authored SDK IDs never participate in heuristic matching.

## Command adapter

`exec` passes an argument vector to a native child process. The parent measures wall time and emits a single `process` root with `process.exit_code` and `process.stdout` (null, text or json). Default collection leaves all three standard descriptors inherited. Opt-in stdout collection forwards bytes and keeps at most 64 KiB plus one overflow byte. Invalid or incomplete values cannot establish equality. No paired process can establish equal inputs: stdin, files and environment are not observed.

Instead of capturing stdout, `exec-steps` accepts application events in a private temporary file. This is an opt-in contract, not function discovery. Step times use a common application origin. Their parent and dependency IDs describe logical structure, not a promise of interval containment. Records are validated against the process duration and the same DAG rules as SDK spans. A process without requested stdout is not a step result. The child runtime is not identified by the Python launcher, so compatible command measurements remain `unverified`. See the [step contract](guide.md#exec).

`run` and `exec` preflight the destination without creating the trace directory or a pending trace in the input tree. Publishing starts after execution; SDK spans still stream to a temporary file. The external JSON adapters check safe integer range and compare the original decimal token with the shortest round-trip spelling of the float. Unsafe values invalidate whole JSON stdout or produce a field-specific `capture_gaps` entry for steps and spans. Explicit JSON null remains distinct. This check does not reinterpret existing SDK traces.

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

The ordered token stream of an enclosing scope includes declaration headers, defaults and decorators. Only a function's suite belongs to its call frame. A class owns its class body and method declarations. A one-line `def` may therefore contribute two distinct fingerprints on one physical line. Moving a declaration across an assignment changes the enclosing hash without renaming the function. A pure reordering reports all changed slots; it does not infer which statement the developer dragged.

An explicit line join outside brackets does not emit a token. When adjacent meaningful tokens cross physical lines without a logical newline, mark the preceding line fingerprint. This distinguishes a joined expression from two statements without hashing comments, a final newline or a redundant backslash inside parentheses. New entry nodes mark this convention with `source_format: "logical-v1"`. A mixed-format comparison automatically suppresses source verdicts.

The CLI records startup imports before loading the analyzer. A script-style `__main__` and scoped module cache give visible project-local modules precedence over names preloaded by the analyzer, not over built-ins or interpreter startup modules. The CLI releases affected pure-Python standard-library consumers of shadowed imports, including direct function bindings. It removes the launcher path and respects safe-path / isolated mode. Import discovery and cache scoping use the same effective project and `PYTHONPATH` directories; the source manifest never indexes outside the project. The previous module entries and import path are restored even on error. A script inspecting the whole module cache can still detect profiling. Use `exec` when the interpreter startup state is part of the result. Normal control-flow exits supersede a previously handled exception in the frame; the run exit code remains independent.

The runner aggregates active frames under one node per symbol. Re-entering a suspended coroutine is not a new invocation. Synchronous blocking counts as active time. The profiler subtracts measured callback time, but event dispatch and altered execution overhead remain. A node's billed inclusive time counts only its outermost recursion depth. Caller counts retain recursive back edges even when drawing them would violate the DAG. Ordering into a DAG is for visualization, not a full event log.

| JSONL extension | Interpretation |
|---|---|
| `profile.file`, `line`, `end_line`, `code_hash` | Relative location and token fingerprint, independent of the stable ID |
| `calls`, `self_ms`, `mean_ms`, `max_ms`, `max_call` | Count, exclusive time, mean active inclusive time/call, maximum and its 1-based ordinal |
| `call_us`, `intervals` | Up to 128 active invocation durations in entry order, and independently up to 128 outer segments `[start_us, duration_us]` |
| `run_end.measurement` | `collector`, `lines`, `io` plus a runtime bundle: `implementation`, `python` (major.minor.patch), `platform`, `machine`. Optional on v1 readers; mode-only stamps are supported. Automatic I/O capture defaults to 8 calls per function; its optional `io_limit` (1–128) requires `io=true`, not SDK. Full SDK captures instead record `max_chars` (64–1,000,000); a missing SDK budget is not assumed to be the default. A different case, collector, I/O budget or runtime prevents relative timing verdicts. |
| `profile.scope`, `source_index[].scope` | `module`, `class` or `function`. A module or class frame contributes execution evidence but no business arguments or return. |
| `source_index[].bindings` | Declaration lines `[line, "definition" or "decorator", qualified name]` owned by the enclosing frame. |
| `profile.unobservable_lines` | Indexed lines without their own bytecode location or observed event. The interpreter may fold constant expressions. |
| `capture_gaps` | Literal JSON Pointers by field, e.g. `{"output":["/items/0/note"]}`. A root pointer `""` excludes the entire field. |
| `profile.hit_lines` | Presence-only sorted line numbers from `--hits`; `line_metrics` remains empty. An empty hit set is different from unknown coverage. |
| `line_metrics` | Tuples `[line, hits, self_us]`; absent observations are different from zero elapsed microseconds |
| `callers`, `io_count` | Direct caller ID → count; number of argument/return pairs kept. One pair is unwrapped, multiple pairs form arrays. A comparison with multiple samples wraps a single sample on the other side. |
| `source_index` | On the entry node: symbols, including cold functions. Each symbol has `lines` of `[number, fingerprint, optional text]`. No text unless requested. |

When both indexes use the same format, the engine compares per-symbol fingerprints. Old indexes remain readable; different scope or line-join conventions trigger `SOURCE_INDEX_MISMATCH` and skip `code` and `uncovered`. Recapture both sides before checking code changes. Independent runtime evidence can still be compared.

`code_changes` is separate from the executed node union: a cold edit cannot invent a duration. `bindings_before/after` mark declaration activity. A null `hit_after` means no line measurements; an empty array means no matching event. `unknown_after` lists changed lines with no independent observation point. The `uncovered` rule ignores deleted symbols and unknown lines. It fails when the target scope was not seen or an observable edited target line was missed. With incomplete evidence and no proven miss, the rule is skipped. This is not branch coverage.

### Bounded call evidence

Automatic `--io` retains the first N calls (default 8). Entry order is meaningful, not a business identifier. If either side has `SAMPLED_IO`, `io_diff.sample_prefix` caps scoring at the smallest sampled cutoff. Never trim a shorter, complete side to conceal an actual added call within that range. The original arrays and `calls_changed` remain available. `io_diff.comparable` covers recorded arguments; `output_comparable` also requires successful, observed returns. `GENERATOR_OUTPUT_OMITTED` and `SUSPENDED` do not imply a real `null` result.

After sample alignment, exclude the union of missing input paths on both sides from input scoring, and likewise for output. Gaps use literal JSON Pointer segments (`~0` for `~`, `~1` for `/`); `*` has no special meaning. Missing keys or a lost tail may invalidate a whole container. A partial field cannot establish equality, but complete siblings still produce edits. A legacy lossy warning without `capture_gaps` conservatively disqualifies both fields; a literal marker string alone never does. The `input_incomplete` and `output_incomplete` flags describe missing captured values, not the separate operation-list display cap.

### Optional presence monitoring

With `--hits`, the regular function profiler registers local LINE events on the specific code object when the main thread first enters it. The callback records a line number and disables subsequent events for that bytecode location. One line can have several locations. Events from other threads never disable the owner’s observation. No hit counts or line costs are synthesized. Cleanup releases the selected slot and local event masks on success or failure. This does not accelerate full `--lines` tracing or profile native code.

### OTLP repeat alignment

Only compare explicit IDs with explicit IDs. For generated labels, anchor singletons and then occurrences that have a unique complete input on both sides. This allows calls to move between parents without hiding topology changes. Next walk resolved parent pairs with an iterative queue, matching sole children per label or inputs unique within that sibling group. Display the remainder in start order, preferring peers under matched parents. Such a position cannot establish identity; exclude it from per-node timing, I/O and recovery claims. Never use output, latency or the original span ID as matching evidence. A business input can change; when identity is critical, specify explicit IDs.

Canonical tokens are transient, type-aware structural tuples. Object keys are sorted, lists preserve order, booleans do not equal integers. A redaction marker, input capture limit or null input prevents this match. Exports contain the matching method and provisional IDs, never input-derived tokens. Reproject both parents and node IDs into a collision-free namespace without mutating the validated runs.

An edge touching a positional match stays visible with `scored=false`. Only scored changes affect the edge counters; `summary.unscored_edges` counts the rest. A resolved child with an uncertain direct parent gets `ambiguous_parent`. Its own I/O and timing remain eligible. A provisional OTLP ID is not a cohort key: repeated-run analysis requires explicit IDs or raises `UNSTABLE_OTLP_IDS`.

## Comparison acceptance matrix

One stable ID, matched case, equivalent recorded inputs and successful outputs unless noted. Threshold 20%, floor 0 ms. The API keeps **all** reasons as well as a single display state.

| Base → target | Expected result |
|---|---|
| Local `json.py` shadows an analyzer dependency | script prints the same value as native Python; the local function is traced |
| Isolated Python zipapp with a local `json.py` | no launcher or script directory inserted; native module and search path preserved |
| Numeric step field `1e-401` beside `1.25` | first field unverified, second still comparable; no false equality with zero |
| Scoped pre-join fingerprints versus `logical-v1` | source warning and skipped rules, no invented edits or misses |
| Remove explicit join after `return 10` before `+ 5` | 15 → 10, changed revision, `code` fails |
| Duplicate lines in the reference reorder fixture | both engines report target lines 3, 4 hit; no fabricated miss at line 6 |
| Handled `ValueError` followed by `SystemExit(0)` | successful run and node, no stale error |
| Complete OTLP results except one missing target output | keep its input, skip `output` if no proven drift; `output,skipped` exits 1 |
| Same label for both trend cohorts | `SAME_VERSION`; CLI exits 2, HTTP returns 400, offline rejects |
| Successful process with unusable requested stdout | forward bytes, exclude unverified output, strict gate exits 1 |
| Stable step IDs across Node.js and Go; fee 0 → 600 | two output drifts, same-input lead at `shipping`, upstream lead at `invoice` |
| Move `def price(r=rate)` across `rate=6` | stable function ID, different revision and enclosing fingerprint; `code` fails |
| Change a default or decorator on an executed definition | hit in the enclosing scope, no implied function-body execution |
| Change `Config.price` in an executed class | hit in class scope; no implicit business return |
| Ordinary or static `cls` argument 5 → 6 | input change, no same-input lead; verified method receivers omitted |
| Same 120-character output at SDK budgets 64 and 256 | no drift; skip `output` and relative timing, strict `output,skipped` exits 1 |
| Truncated note plus a complete fee 0 → 600 | only fee is scored, `output` fails rather than skipping |
| Generator plus unchanged helper | skip `output`; a helper cannot supply the missing yield evidence |
| Identical code, `--lines` on one side only | `CAPTURE_MODE_MISMATCH`, raw deltas retained; no relative regression or exact-match claim |
| Same script with different `case_id` | `CASE_MISMATCH`, skip relative timing; preserve other evidence |
| Identical 12 calls, I/O budgets 8 vs 12 | `sample_prefix=8`; no invented I/O changes; timing incomparable |
| Drift only on call 9 with both budgets set to 12 | One output drift; default budget 8 shows limited capture instead |
| Generator / unfinished return vs a value | No output verdict; recorded inputs remain eligible |
| Requested `output` with no recorded I/O | `gate.skipped=["output"]`; add `skipped` to the policy for exit 1 |
| Mixed runtime in one cohort | `incomparable` even with enough samples; error counts and observed percentiles retained |
| Both legacy without detected mismatch | `unverified`; preserve existing thresholds |
| Repeated OTLP A,B → B,A, same input/output per key | no scored drift; no input-derived IDs |
| Same reorder plus one changed result | exactly one output drift |
| Indistinguishable retries | `unresolved` + warning, no scored I/O or node regression; target errors stay red |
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
| Edited 2 observable lines; only 1 emits a line event | `1/2 lines hit`; `uncovered` fails |
| Duplicate ID / unknown dependency / cycle in one run | Reject with `DUPLICATE_NODE_ID` / `MISSING_PARENT` / `CYCLE` |

See [execution scopes](../tests/integration/test_execution_scopes.py), [capture evidence](../tests/sdk/test_capture_evidence.py), [timing compatibility](../tests/engine/test_measurement.py), [OTLP alignment](../tests/integration/test_otel.py), [line presence](../tests/integration/test_hits.py), [engine tests](../tests/engine/test_status.py) and [edit loop tests](../tests/integration/test_edit_loop.py) for executable criteria.

## Determinism

- Align on the union of stable node IDs. Sort nodes and edges by ID and pairs of IDs. No UUID, wall-clock or filesystem call occurs inside the diff engine.
- Target missing → removed. Target failed → error. Base missing → added. A position-only OTLP match, an uncertain parent alone, or incomplete I/O with no proven change → unresolved. Otherwise a change reason means changed; remaining rows are unchanged. Reasons are independent, so a failing newly inserted step is red with both facts present.
- Compare direct predecessors, not ancestors. An inserted gateway changes its immediate downstream node, not every descendant. Show target edges first when the union contains a cycle. Add old edges in sorted order if they preserve acyclicity. Other edges have `layout=false`, remain in the report, and appear in the base view.
- Compare JSON objects regardless of key order. Arrays are ordered and compared by index. Missing differs from null, booleans differ from numbers, numeric 1 equals 1.0. Operations describe edits relative to the original, not a sequential RFC 6902 patch. Line ranges are zero-based and half-open. Whitespace and line endings matter.
- Failed results are not scored as normal output drift. Metadata-only runs have no comparable IO. A masked input cannot support an identical-input lead. Hiding a field never removes it from the raw report.
- `exact_match` concerns scored business fields and equal latency, not run IDs, timestamps, absolute start offsets or tags. Green also covers ignored edits and sub-threshold timing changes; review capture warnings.
- `delta_ms = target - base`; percentage uses base as denominator. A change from 0 to a positive value has `delta_pct=null` and trend `from_zero`. Two zeros yield 0%. An unpaired node has no delta. An absolute floor also applies to changes from zero.
- Wall time is independent of child sums. Overlapping spans, Python execution, scheduling and instrumentation affect the total. Largest absolute node regression is a lead, not exclusive-time attribution.
- Cohorts use nearest rank: the sorted element at one-based index `ceil(p × n)`. A missing node does not contribute zeroes. If both cohorts contain observations but one is too small, no stable regression is asserted.
- The same-input diagnostic uses visible recorded inputs, not hidden state, environment variables, model randomness or network responses. Direct-parent drift is correlation, not proof of propagation.

## Runtime boundaries

The engine accepts plain `{"nodes":[...],"meta":{...}}` objects. `compare` never changes them. Treat returned nested records as read-only. Human CI summaries omit payloads. The ASGI integration is optional and imports no framework. The loopback dashboard consumes the Python engine output. The downloadable HTML uses a separate browser comparator, bundled UI assets, and no API calls. The gateway demo adds synthetic historical samples in memory; the electricity demo ships two measured executions with fixed display metadata.

Python and [the offline matcher](../frontend/src/sequence.ts) choose the longest contiguous equal block, breaking ties by the earliest base start then earliest target start, without an automatic frequent-line filter. Text preserves line terminators. Above 1,000,000 line pairs, text uses a single enclosing replacement. Source trims exact common ends only when over budget. A remaining oversized source window that shares tokens gets `alignment_limited`; a called scope has unknown line hits there. An edit is still a code change, not a reason to invent a coverage failure. Pure permutations use displaced slots before the size rule. [Differential tests](../frontend/tests/sequence.spec.ts) compare both implementations.

## 中文要点

- 根节点允许多个；父级是直接依赖集合，不把整个祖先链塞进 ID。新增、跳过与报错分别记录，主状态按优先级唯一选取。
- 采集模式、样本上限、运行环境或场景不一致时保留耗时实测值，不判定相对性能回退。按调用次数采样只比较有效前缀；截断、脱敏或不可序列化的字段不参与判定，完整的同级字段照常比较。未记录的返回值不是 `null`。
- 同名 OTLP 调用优先依据稳定 ID、完整唯一输入与已对齐的上游。仅凭位置排列时显示「待核对」，相关边仍显示但不作拓扑变更结论。
- 默认参数与装饰器在外层定义时求值，类体有独立执行帧。未调用函数不等于没执行定义；解释器未提供独立行事件的位置标为「未知」，不误判为未命中。
- 相同输入但输出不同是排查线索，不代表已排除外部依赖、随机性或未采集的状态。上下游同时漂移也不自动等于因果关系。
- 调用时间包含嵌套开销，禁止对各节点简单求和。分位数是描述统计，不等同于置信结论；应先核对样本数与错误数。
- JSONL 行级规范之外，还要检查同一运行的元数据一致性、重复 ID、悬空父级、环和尾行计数。
