# TraceDiff reference / 使用手册

Python 3.10+ · No mandatory dependencies · v1 file format

## 1. Capture / 采集

```python
from tracediff import trace_node, trace_run, load_run, compare

with trace_run("build-7", case_id="checkout-100", directory=".tracediff/traces",
               capture="full", redact_keys=["customer_email"], strict=True) as run:
    with trace_node("Subtotal", node_id="subtotal") as subtotal:
        subtotal.set_input([2500, 7500])
        amount = subtotal.set_output(10000)
    with trace_node("Shipping", node_id="shipping", parent_id="subtotal") as shipping:
        shipping.set_input({"amount": amount})
        shipping.set_output(0)

if run.published:
    data = load_run(run.path)
    print(data["meta"]["duration_ms"])
```

| Option | Contract |
|---|---|
| `version` | Required for `trace_run`. Use a build ID or branch label. A run can contain only one version. |
| `case_id` | Defaults to `default`. Use the same fixture or scenario label across releases. Not a request ID. |
| `node_id` | Defaults to `name`. Stable across versions, unique per run. For retries, set explicit IDs such as `retry:1`. |
| `parent_id` | Defaults to the enclosing scope. Pass `None` to start a separate root. Add other dependencies with `depends_on=["b"]`. Do not repeat the primary parent. |
| `directory` | Overrides `TRACEDIFF_DIR`, default `.tracediff/traces`, relative to the process working directory. |
| `capture` | `full` (regular SDK) or `metadata`. Explicit option takes precedence over `TRACEDIFF_CAPTURE`. |
| `max_chars` | Per-snapshot budget, default 65,536. Supported range 64–1,000,000. Very large values may be replaced by a marker. |
| `strict` | False: capture/storage failures normally discard the run and issue a RuntimeWarning. True: surface instrumentation failures during tests. Business exceptions always take priority. |
| `enabled` | False suppresses this run and its nested scopes. `TRACEDIFF_DISABLED=1` is a global off switch. |
| `span.mark_error(exc)` | Mark a returned failure without raising. The outer run remains successful unless an exception escapes or `run.failed=True` is set. |

Decorators bind arguments, including defaults, and omit `self` and `cls`. The body of a sync function or coroutine is timed, not the initial input snapshot or final decorator output snapshot. Explicit spans measure the entire context. A parent includes work done while child spans are open. Context propagation follows `contextvars`; await or join all child work before leaving the run. For thread pools use an explicit copied context per worker. Generators need `with trace_node(...)` around consumption.

采集按执行完成顺序写入，分析按 ID 和依赖关系对齐。串联步骤必须主动传入 `parent_id`；同一个函数执行多次应设置稳定的业务节点名。自动捕获仅支持 JSON 值及可转换的元组，建议将对象主动映射为小型、脱敏的字典；不要把 ORM 对象、会话或文件句柄直接交给采集器。

<a id="asgi"></a>
## 2. ASGI integration / 后端接入

```python
from tracediff.asgi import TraceMiddleware

def instrument(app):
    return TraceMiddleware(
        app, version="build-7", case_id="checkout",
        directory=".tracediff/checkout-http", sample_rate=0.01,
        capture="metadata",
    )
```

Wrap a single ASGI application, or use `app.add_middleware(TraceMiddleware, version="build-7", case_id="orders", sample_rate=0.01)` where supported. The middleware:

- Passes non-HTTP scopes through. For HTTP it creates a request root `http.request` and propagates a context to nested traced functions. Sampling is per request, not per span.
- Does not consume or buffer headers, paths, request bodies or response content. It forwards every response message unchanged. In full mode the root stores method, status and byte count only; nested decorators collect their own values.
- Marks unhandled exceptions, missing responses and returned 5xx responses as failures. A returned 4xx is a response, not an exception. Explicitly mark a failed domain operation if appropriate.
- Defaults to metadata. Prefer one case per comparable endpoint/fixture rather than mixing unrelated requests under a single label. Sample before retaining traffic, measure overhead and define a retention policy.

不要用完整 URL、用户 ID 或客户姓名当作场景名。采样率 `0.01` 代表约 1% 的请求，不保证恰好每 100 次一次。应先在本地或预发环境检查开销。

## 3. CLI / 命令行

```bash
python3 -m tracediff --version
python3 -m tracediff demo --no-open --port 8765
python3 -m tracediff serve --dir .tracediff/traces --port 0
python3 -m tracediff list --dir .tracediff/traces --format json
python3 -m tracediff validate tracediff/demo/fixtures/demo-v1.jsonl
python3 -m tracediff diff demo-v1 demo-v2 --demo --format markdown
python3 -m tracediff trends v1 v2 --demo --case chat-normal --limit 20
python3 -m tracediff suite v1 v2 --demo --fail-on error
```

Server commands run until stopped; use separate terminals. With an SDK install use `tracediff` instead of `python3 -m tracediff`. A portable archive accepts the same subcommands. Generate three independent example files in a **new directory** with `python3 -m tracediff.demo demo-files` (SDK or source tree).

- `diff BASE TARGET`: two IDs from the selected catalog, or paths ending in `.jsonl`. `--threshold 20 --min-delta-ms 0`: regress only when the percent **and** absolute increases are strictly greater. `--max-total-ms 400`: fail if target wall time exceeds the absolute budget regardless of relative change.
- `suite BASE_VERSION TARGET_VERSION`: independently select the newest run by timestamp for each case in both versions. Ties break by descending run ID. No version, no shared cases, or a damaged catalog is an input error, not a green build. Default failures: `missing,error,output,warning`. A target-only case is listed as `new`. A missing case can be explicitly permitted with a different rule set. For reproducible CI use a clean, per-build trace directory populated by the same fixtures in both builds.
- `trends BASE_VERSION TARGET_VERSION`: compare the most recent N independent samples per version for exactly one `--case`. `--limit` accepts 1–200 (default 20). `--min-samples` is at least 2 (default 5). All recorded attempts, including errors, enter latency statistics; read error counts alongside the timing signal.
- `--format text|markdown|json`: only the single-pair JSON report includes complete node payloads. The suite JSON contains identifiers, reasons and metrics. Plain or Markdown reports omit raw I/O but are not anonymous.
- `--ignore /input/id --ignore '/output/items/*/timestamp'` skips selected JSON Pointer subtrees while scoring paired records. `*` matches exactly one segment. Escape `~` as `~0` and `/` as `~1`. Quote wildcards in the shell. Rules apply to **all nodes** in this comparison. Missing vs present parent containers remain structural edits at the parent path. Never use ignore rules as redaction.

### Policy codes

| Command | `--fail-on` list, comma separated |
|---|---|
| diff | `error` (any target error, even handled), `latency` (node regression), `total` (wall-time regression), `input`, `output`, `removed`, `topology` (any node/edge insertion or deletion), `warning` |
| suite | All diff rules plus `new` and `missing` at case level |
| trends | `regression` (both P50 and P95), `watch` (one), `insufficient`, `error` |

`diff` and `trends` report only unless configured. Exit `0` means success under the active policy; `1` means policy failure; `2` means usage, validation or data errors. Redirect Markdown to CI job summaries only after reviewing identifiers.

```bash
python3 -m tracediff suite baseline candidate --dir .tracediff/checkout \
  --fail-on missing,error,output,warning --format markdown > comparison.md
```

## 4. Dashboard / 看板

Use **Compare** to choose the base and target runs independently. The catalog defaults to the latest target and prefers another version from the same case for the baseline. Click a status counter to filter the table and dim unrelated graph nodes. Click any card or table row for input, output, topology and exception views. The switch only hides unchanged cards; it does not invent bypass edges. The table retains the full set unless explicitly filtered.

选择器可搜索版本、运行 ID、场景。对比规则可以调整百分比、毫秒下限与忽略路径。查看完整历史边用「基准」视图。图中连线表示依赖而非严格时间顺序；实际时间看「耗时瀑布」。查看趋势时取最近 N 条而不是只取选中的单条。导入的文件对只供当前页面临时使用，不参与趋势分析，刷新即清除。

## 5. Local API

| Route | Response |
|---|---|
| `GET /api/health` | status, version |
| `GET /api/runs` | metadata list, default pair, indexing issues |
| `GET /api/runs/{id}` | selected full run, not a filesystem path |
| `GET /api/diff?base=demo-v1&target=demo-v2&threshold_pct=20&min_delta_ms=0` | complete report; repeat `ignore` for each path |
| `GET /api/trends?base=v1&target=v2&case=chat-normal&limit=20` | version cohorts and per-node signals |
| `POST /api/preview` | JSON object `{"base": "...JSONL...", "target": "...JSONL..."}`; evaluated in memory; same diff options in query |

Local-only HTTP, no cross-site access, no mutation endpoint. Errors use `{"error":{"code":"...","message":"..."}}`. Metadata indexing reads the last line only; selection validates the entire file. When in doubt use `validate` on individual files.

## 6. Practical limits / 边界

- TraceDiff v1 JSONL only, one complete run per file. 5,000 nodes, 32 MiB per file, catalog footer up to 64 KiB, one directory level below the chosen root. Browser preview request limit: 16 MiB including JSON encoding. Use `serve --dir` for larger local files.
- DAG canvas up to 200 nodes; use the table or waterfall beyond that. Up to 5,000 emitted edits per field; the drawer shows at most 3,000 aligned rows. Long line sequences fall back to an enclosing replacement. Use full JSON for exact inspection. JavaScript numeric display has finite precision; encode very large opaque numeric identifiers as strings.
- No distributed collector, background upload, database, live instrumentation of other processes or semantic LLM verdict. Sampling and interpretation remain under application control.
