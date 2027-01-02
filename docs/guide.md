# TraceDiff reference / 使用手册

Python 3.10+ · No mandatory runtime dependencies · JSONL schema v1

[运行任意命令](#exec) · [Python 自动分析](#profile) · [OTLP 导入](#otel) · [SDK](#sdk) · [ASGI](#asgi) · [命令与 CI](#cli) · [数据格式](schema.json)

<a id="exec"></a>
## Any local command / 从平常的运行命令开始

`exec` is available from v0.4.0. With the [portable CLI](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0.pyz), replace `python3 -m tracediff` with `python3 TraceDiff-0.4.0.pyz`. Run **one** command appropriate to your project. Use the same command again after a change. Run `python3 -m tracediff` in that directory to open the comparison. If you installed the current source with `python3 -m pip install .`, use `tracediff` instead of `python3 -m tracediff`. A matching portable build works from outside the repository.

```bash
python3 -m tracediff exec -- node app.js
python3 -m tracediff exec -- java -jar bill.jar
python3 -m tracediff exec -- ./solver
python3 -m tracediff exec -- ruby bill.rb
python3 -m tracediff exec --stdout json -- node examples/steps/checkout.mjs
```

把选项写在 `--` 之前，后面写平常的可执行程序及其参数。只需计时、退出状态时，不用改任何代码。要看结果，选择 `--stdout text` 或 `--stdout json`。要看内部步骤，使用 `--steps` 或 [OTLP](#otel)。普通 Python 脚本想自动展开函数和修改行，用 [run 或 watch](#profile)。对于常驻服务，优先跟踪单次请求，避免把服务器的整个生命周期当成一次业务耗时。

| Option | Contract |
|---|---|
| `exec -- PROGRAM [ARG ...]` | Direct argument array, no extra shell. Inherits working directory, stdin, stdout and stderr. The command must already work on this machine. Default trace: a `process` node, wall time, exit code, labels and launcher metadata, not raw arguments, stdin, stderr or stdout. |
| `--case cart` | A stable scenario key. Default is a short hash of the command **including** arguments, not the working directory, environment, input files or stdin. Use explicit non-sensitive cases to separate fixtures or align different executables. Use separate trace folders per project. |
| `--label before` | Version label; defaults to a new `run-…` per execution. Automatic terminal comparison uses the previous record of this case. Use distinct stable labels for `suite` and repeat each label for `trends`. |
| `--dir FOLDER` | Same directory selection as `run`. Open custom folders with `python3 -m tracediff serve --dir FOLDER --port 0`. Keep the trace folder outside input globs. |
| `--stdout text` / `--stdout json` | Pipe stdout and copy bytes through. On success, score UTF-8 text (including line endings) or a single JSON value. Send diagnostics to stderr. At most 64 KiB; invalid, oversized, duplicate-key or unsafe numeric JSON is not a comparable value. Masking and snapshot limits still apply. A pipe can change TTY detection, buffering and timing. |
| `--steps` / `--steps --io` | Consume the temporary step file described below. Metadata only by default. Use `--io` for bounded, explicit step values. Cannot combine with `--stdout`. |

**Timing and exit codes.** The process interval includes launch, waits, any build inside the command and opt-in stdout forwarding. Build once before measuring compiled code. Total time is not the sum of overlapping steps. Matching command stamps are `unverified`: they identify the launcher, not the child VM, compiler or flags. Keep those conditions fixed yourself. The command's stdout remains for pipelines; TraceDiff writes its summary to stderr. With a valid capture, `exec` returns the child status (POSIX signals: `128 + signal`; raw negative return code in the record), **not** a regression verdict. Invalid invocation, failed launch or invalid trace data returns 2. Compare separately for CI.

**Files and precision.** `run` and `exec` check the destination before launch and create the pending trace only after execution. Previous traces are still files: choose an external `--dir` if the program enumerates its input directory. For JSON stdout, steps and OTLP I/O, use strings for IDs above 9,007,199,254,740,991 and for high-precision decimals. If a number exceeds the safe range or changes on decimal round-trip (e.g. `1e-401` → `0`), `UNSAFE_NUMBER` excludes the requested JSON stdout as a whole, or only the affected fields of a step/span. Independent siblings remain comparable. Use integer cents for money.

程序会遍历工作目录时，把 `--dir` 指向项目外；历史记录仍会被后续运行看到。金额建议用整数分，如 `600` 表示 6 元。大整数 ID 和高精度小数请用字符串，避免舍入后被误判为相等。

### Step contract / 每个步骤只需一行 JSON

With `--steps`, append UTF-8 JSON lines to the file named by `TRACEDIFF_STEPS`. Do not write step events to stdout. Write I/O only when `TRACEDIFF_STEP_IO` equals `1`. Here is one possible file:

```jsonl
{"node_id":"shipping","start_us":20,"duration_us":8,"input":{"amount":10000},"output":{"fee_cents":0}}
{"node_id":"invoice","parent_id":"shipping","start_us":35,"duration_us":4,"input":{"amount":10000,"fee_cents":0},"output":{"total_cents":10000}}
```

- `node_id`: unique within the run and stable across versions; `process` is reserved. `name` is optional. `parent_id` defaults to `process`. Use `depends_on` for additional unique predecessors. No cycles or missing parents. For parallel workers use one clock origin and serialize writes.
- `start_us` and `duration_us`: non-negative integer microseconds from an application monotonic origin and elapsed time, respectively. The end must fit inside the measured process lifetime. The application's zero is not the OS launch instant: the waterfall shows relative application positions, not exact VM startup.
- `status`: `ok` by default or `error` (generic failure, no exception text). Optional `input` and `output` are independent JSON values. Explicit `null` counts; missing values do not. Encode large numeric identifiers as strings. Never put secrets into names or event content.
- Close and flush before exit. A successful command with no events is a configuration error; a command failing before its first event still records its exit code. A malformed stream does not publish a partial file. Limits: 4,999 steps plus the process root, 32 MiB for the step stream and separately for the final trace.

Run the [Node.js](../examples/steps/checkout.mjs) or [Go](../examples/steps/checkout.go) implementation without any runtime library. The following needs only Node.js and Python:

```bash
python3 -m tracediff exec --steps --io --case cart --label before -- node examples/steps/checkout.mjs baseline
python3 -m tracediff exec --steps --io --case cart --label after -- node examples/steps/checkout.mjs candidate
python3 -m tracediff suite before after --fail-on missing,error,output,skipped
# Expected exit 1. Re-run the correct implementation under a new label:
python3 -m tracediff exec --steps --io --case cart --label fixed -- node examples/steps/checkout.mjs baseline
python3 -m tracediff suite before fixed --fail-on missing,error,output,skipped
# Expected exit 0.
```

`shipping` first changes `/fee_cents` at the same amount; `invoice` receives the changed fee. The process root does not count as captured business I/O in step mode. To block removed or newly added nodes too, request `topology`. If the program already exports complete service traces, no step adapter is needed.

<a id="profile"></a>
## From an edit to a measurement / 自动分析

Use the same Python environment, input data, working directory and flags before and after a change. The Python process must already be able to run your project. TraceDiff does not install that project's dependencies. A bare `python3 -m tracediff` opens existing records, or the bundled demo if none are present. The HTML viewer shows traces; it does **not** run code.

```bash
# From this repository. With the local portable build replace "-m tracediff" with "TraceDiff-0.4.0.pyz".
python3 -m tracediff run --lines examples/energy.py
python3 -m tracediff watch --lines --source --io examples/energy.py
```

Put full TraceDiff options **before** the script. Everything after its name,
including a literal `--`, is passed to the program. For example,
`python3 -m tracediff run --root . --case morning jobs/load.py --date 2026-01-01`
passes `--date 2026-01-01` to `jobs/load.py`. For a filename starting with
a dash, put a separate `--` before it: `python3 -m tracediff run -- -bill.py --raw`.
Use a separate `--dir` for each project.

| Option | Effect |
|---|---|
| `run` | Execute once. The script keeps its stdout; the timing table and differences from the previous case go to stderr. A script's nonzero exit status is not a failed comparison policy. |
| `watch` | Execute immediately, then repeat in a new process on a settled save. The loopback dashboard follows the last two records of this case, even if their labels match. Click **Pause updates** to inspect history. Ctrl+C stops the watcher. |
| `--hits` | Python 3.12+ with `sys.monitoring`: record line presence only, including missed edits. Still records function times. No line counters, no line costs. Mutually exclusive with `--lines`. |
| `--lines` | Enable Python line events, hit counts and accumulated self time. High overhead in tight loops. Function profiles work without it. |
| `--source` | Include project source snippets (up to 500 characters per indexed line), including uncalled functions. Otherwise store relative paths, names, line numbers and fingerprints only. |
| `--io-limit N` | With explicit `--io` on `run` and `watch` only: 1–128 calls per function. Use the same budget on both sides. Higher limits can increase overhead, record size and sensitive data exposure. |
| `--io` | Record the first 8 argument/return pairs per function by default, in entry order. Omits verified `self`/`cls` method receivers only; bounded JSON snapshots, not process stdout or generator yields. Enables exception details in the trace. |
| `--root` | Project root for discovering local imports. Defaults to script directory; must contain the script. Static scan: at most 512 local files and 8 MiB of source. |
| `--label`, `--case` | Version defaults to a code fingerprint. Case defaults to relative entry path plus argument fingerprint, if any. Set explicit labels for matching releases or cases. Never put private data into labels. |
| `--dir` | Record directory, then `TRACEDIFF_DIR`, then `.tracediff/traces`. Relative paths are anchored when the command starts. A running dashboard keeps refreshing that directory even after a working directory change. |
| `--port 0`, `--no-open` | For `watch`, `serve`, `demo` and `otel` web mode: choose a free port and/or skip browser launch. The terminal prints the URL. |

**Only watch repeatable entry points.** The program runs with your normal permissions, including network calls and writes. Review its side effects first. Pausing the view does not stop reruns. The watcher polls file metadata and debounces saves. It does not watch arbitrary data files, environment changes, dynamically loaded modules or new, undiscovered files. A syntactically invalid entry is rejected; a bad save during an active session keeps the last valid records until you fix it.

**Imports.** The profiler gives the target a script-style `__main__` and sets aside analyzer-loaded names shadowed by local modules (e.g. `json.py`). The script directory and project root normally come first. With Python `-I` or `-P` (3.11+), neither is prepended. Existing `PYTHONPATH` directories such as `src/` keep their order; `-E` and `-I` ignore them. Static indexing stays within the project root. Interpreter startup imports are preserved and the scoped cache is restored after execution.

**Argument lifetime.** Reading Python frame locals can keep an object alive
after a parameter is deleted or replaced. TraceDiff chooses how to collect
evidence before recording the call:

| CPython | Behavior |
|---|---|
| 3.10 | Use temporary instruction events around selected writes in generators, coroutines and closures. If the indexed code contains a nested write to a suspended function's argument cell, run the script **once** in a native child instead. |
| 3.11–3.12 | Skip the input snapshot for functions that can write or delete arguments or share a mutable closure binding. A write on an untaken branch can also trigger this precaution. |
| 3.13–3.14 | Read the current arguments through Python's write-through locals proxy. No lifetime-based input skip is needed. |

`INPUT_CAPTURE_SKIPPED` and an input gap mean **unknown**, not an input of
`None`. Timings and complete return fields can still be checked. Use
`--fail-on input,output,skipped` if both are required. To record a stable
projection explicitly, use a small SDK span.

The 3.10 native fallback reports `LIFETIME_UNCERTAIN`, process time (including
startup) and exit status. It forwards stdout without recording it, even with
`--io`. It does not capture line hits, source edits or function returns.
It uses the same working directory and interpreter flags. A separate
`--root` is prepended to the child's `PYTHONPATH` only when Python permits
it; `-E` and `-I` ignore that path. Use 3.11+ for function data. If a risky
dynamic frame is detected only after execution starts, TraceDiff warns and
marks affected samples incomplete rather than running the program twice.

在 CPython 3.10 中，如果索引发现生成器或协程的参数会被内层闭包改写，TraceDiff 会直接用原生子进程执行一次，只记录进程耗时和退出状态。不会重跑，也不会把没采到的输出算作一致。需要函数级证据时建议使用 3.11 以上版本。用 `--fail-on output,uncovered,skipped` 要求输出和覆盖证据齐全；只写 `skipped` 不会主动请求这两项检查。

**When to prefer `exec`.** The profiler runs inside a Python interpreter. Code inspecting `sys.modules` or `sys.gettrace()` can still see the analyzer. Custom import hooks, startup code, mutations of shared modules and other threads can affect behavior. For native interpreter startup, use `exec -- python3 main.py`; this measures the command, not individual Python lines.

如果脚本根据 `sys.modules`、跟踪钩子或插件加载顺序决定执行路径，优先用 `exec -- python3 main.py` 启动独立进程。需要函数级证据时再用 `run`，并用相同输入核对原生结果。

### Choose a measurement / 如何选采集模式

只比较函数耗时：两边都不加逐行选项。只想知道 AI 改的行是否执行过：两边用 `--hits`，保留函数耗时和命中行号。需要逐行次数和计时：两边用 `--lines`。普通采集与逐行采集不可直接比较速度。不要把整段代码只走到一行当成所有分支都覆盖了。

`--hits` needs an interpreter with local monitoring events. It uses a free general-purpose tool slot (3 or 4); it never takes over another tool. A missing API or a busy slot returns a data/usage error instead of silently changing modes. On 3.10–3.11 use `--lines` for line observations, or omit both flags for a lighter function profile. [Reproduce the loop benchmark](verification.md#profile-cost).

**Sampling is a prefix, not random coverage.** With `--io` on a 12-call function, a change only on call 9 is outside the default budget. Try `python3 -m tracediff run --io --io-limit 12 jobs/load.py` on both versions or isolate that input. A sampled node has `SAMPLED_IO`; `io_diff.sample_prefix` is the smallest cutoff among truncated sides. The diff scores calls through that position only. Actual call counts still matter: 7 complete calls versus the first 8 of 12 yields one observed addition, not five. The raw records remain visible. Omitted generator results and unfinished return values are not JSON nulls: `output_comparable=false` skips that node’s output comparison, not its recorded arguments.

每个函数按进入顺序取前 N 次，不是随机采样。两边都加 `--io --io-limit 12` 可以核对第 9 次；看板中 `8/12` 表示 12 次里只记录了前 8 次的 I/O。看不到的尾部不参与输出判定。增加上限前先确认数据可保存，优先单独复现异常输入。

**How to read the results:**

- Start with the edited functions. Red and green source lines show the old and new line numbers, hit counts, and measured line self time. The function row shows the whole function's latency difference, not the isolated effect of that line. Multiple simultaneous edits, inputs, hardware, randomness and scheduling can confound a comparison.
- **Self** excludes tracked nested functions. **Inclusive** counts the function's active time including children, without repeated nesting of the same recursive function. **Mean** and **slowest** include nested calls per invocation; recursive calls overlap. **Wall** is a separate elapsed measurement around script execution including the effects of tracing. Time in uninstrumented libraries, native code and waits can appear in the calling line's self time. This is not CPU time.
- TraceDiff observes the main thread, local modules, class bodies and named Python functions in the static import closure. Other processes/threads, native kernels, lambdas, dynamically generated code and nested library internals do not receive separate nodes. Async and generator resumptions are not new calls; suspended intervals are excluded from the function's active time. An async runtime's logical task relationships need not match the observed stack. Use explicit SDK spans for request wall time.
- **Not run** means no observed execution for that function. **Not hit** means no Python line event on that line. Definitions, defaults and decorators are observed in their enclosing frame; class bodies have their own frame. A hit there does not prove the function body ran. Folded or continuation lines without a separate bytecode location are unknown, not missed. This is an investigation aid, not proof of branch coverage. **No measurement** is not a zero. Sub-microsecond observations may round to zero.
- Drill down from an altered return value to **Direct callers**. Consecutive calls are compared by ordinal, not by business key. The first 128 per-call durations and first 128 outer active intervals are retained independently. If the order changes, compare inputs or use explicit IDs. Use the same capture flags in both versions.
- For stable measurements, repeat representative cases on comparable hosts, compare P50 and P95, then confirm optimizations outside the profiler. Do not run another debugger, coverage tool or profiler that replaces the same Python trace hook.

中文速查：先固定输入和环境，选择一个能反复执行的测试入口。默认只有计时和指纹；要确认实际返回值，加 `--io`，要看源码，加 `--source`。代码行的数字是本行累计自身耗时，不是改动对全系统的因果贡献。「未执行」可能是测试没覆盖；函数默认值与装饰器按定义阶段观察，类属性按类体观察。定义命中不等于函数被调用；无法单独观察的行标为未知。第三方库、其他线程和 GPU 内部不会自动展开。

<a id="otel"></a>
## Language-neutral trace pairs / 跨语言接入

```bash
python3 -m tracediff otel examples/otel/before.json examples/otel/after.json --io
# Non-interactive comparison. Expected status 1 because the route regressed by 60%.
python3 -m tracediff otel examples/otel/before.json examples/otel/after.json --format text --fail-on latency
```

[Before](../examples/otel/before.json) and [after](../examples/otel/after.json) simulate a delivery route. These are OTLP/JSON request objects, not TraceDiff JSONL. Any exporter language can be used if the following contract holds:

- One JSON document per side, with `resourceSpans[].scopeSpans[].spans[]` for a single trace. Include every referenced parent. A stream of batches, a vendor-specific format and binary protobuf are not accepted. No collector runs inside TraceDiff.
- Use nonzero hexadecimal 32-digit trace IDs and 16-digit span IDs, nanosecond Unix timestamps as decimal strings or integers, numeric status codes (0/1/2). Status 2 marks an error. Time is rounded to the nearest microsecond. Total time spans earliest start to latest end. Verify clocks across machines.
- Prefer a unique, stable `tracediff.node_id` string attribute. It always wins. The fallback identifier is `service.name::span name`. Automatic names cannot take an explicit ID. Repeated spans first get provisional per-file IDs, then the pair comparator remaps IDs and parent edges together.
- For repeats, `alignment.method` reports a complete unique input (`input`), a sole child with this label under a resolved parent (`parent`), a unique input under that parent (`parent_input`), or an unverified display pairing (`position`). Only the first three are scored. Repeated null, masked, missing or truncated inputs are not evidence of identity. Outputs, durations and OTLP trace/span IDs are never matching keys. Ignore rules apply to diff scoring, not alignment.
- Unresolved repeats have `AMBIGUOUS_ALIGNMENT` and the neutral status `unresolved`, not green or an invented regression. Errors remain red. Inspect the raw sides; chronological pairing does not establish that a particular attempt moved, recovered or changed. `--fail-on ambiguous` can require identity evidence. A partial match still scores other nodes and total time. An incident edge is preserved with `scored=false` and excluded from the added/removed counters; see `summary.unscored_edges`. A resolved child can carry `ambiguous_parent` while its own I/O is still scored.
- Repeated-run trends require an explicit `tracediff.node_id` on **every** OTLP span. Generated identities are pair-local; the engine rejects them with `UNSTABLE_OTLP_IDS` rather than merging unrelated samples. Use the Python `otel` command for a pair; the standalone HTML reads TraceDiff JSONL, not OTLP.
- By default, compare identity, status, edges and latency. `--io` reads `tracediff.input` and `tracediff.output` independently as strings (JSON when parseable). A missing output on a paired successful span sets a root gap; complete inputs can still establish identity. `--fail-on output,skipped` blocks an unverified result even if another span has equal output. Other attributes, original IDs and error details are not copied into the comparison. The mapping happens in memory; no TraceDiff files are written.
- `otel` opens the dashboard by default. With `--fail-on`, `--max-total-ms`, ignore paths or non-default thresholds it prints a terminal report and exits. Choose `--format text|markdown|json|impact` explicitly to control the report. Explicit `--format web` does not accept CLI rules. For source or per-line metrics use Python profiling, not OTLP imports.

每侧需要一份包含完整调用链的 OTLP/JSON 文件，不是任意日志。示例的路线计算从 20 增至 32 ms；启用 `--io` 可看到 3400 → 3620 米。带 `--io --fail-on output,skipped` 时直接输出终端报告，缺少输出的已配对节点会被点名，不必额外指定 `--format`。重排的同名调用可用唯一输入或已对齐的父节点匹配。无法区分的重试按顺序展示为「待核对」，不判定节点耗时或 I/O，报错仍可见。生产环境优先提供稳定且不含隐私的业务 ID。

<a id="sdk"></a>
## 1. SDK capture / 采集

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
| `directory` | Overrides `TRACEDIFF_DIR`, default `.tracediff/traces`. Relative paths are anchored when `trace_run` starts. A later `os.chdir()` does not move `run.path`. |
| `capture` | `full` (regular SDK) or `metadata`. Explicit option takes precedence over `TRACEDIFF_CAPTURE`. |
| `max_chars` | Per-snapshot budget, default 65,536. Supported range 64–1,000,000. Full captures record it in `measurement.max_chars`. A mismatched budget disables relative timing, not comparison of complete values. |
| `strict` | False: capture/storage failures normally discard the run and issue a RuntimeWarning. True: surface instrumentation failures during tests. Business exceptions always take priority. |
| `enabled` | False suppresses this run and its nested scopes. `TRACEDIFF_DISABLED=1` is a global SDK off switch, not a profiler switch. |
| `span.mark_error(exc)` | Mark a returned failure without raising. The outer run remains successful unless an exception escapes or `run.failed=True` is set. |

For SDK and CLI recording, use a real directory for the trace root and each version folder, not a symlink. System aliases higher in the path (e.g. macOS `/var`) are fine.

录制时请把 `directory` 或 `--dir` 指向实际目录，记录根目录和版本子目录不能是符号链接。相对路径以本次采集或看板启动时的工作目录为准；之后切换工作目录不会改变这次记录的保存位置，也不会让已打开的看板切换数据源。

Decorators bind arguments, including defaults. The body of a sync function or coroutine is timed, not the initial input snapshot or final decorator output snapshot. Explicit spans measure the entire context. A parent includes work done while child spans are open. Context propagation follows `contextvars`; await or join all child work before leaving the run. For thread pools use an explicit copied context per worker. A copied context that reaches a completed run is disabled without inspecting its values, while its return value and exception still propagate normally. After POSIX `fork()`, the child cannot append to or publish the inherited writer, and a child-created `trace_run` owns its own file. The automatic profiler also stops in the child, so a worker cannot create a duplicate report. Generators need `with trace_node(...)` around consumption.

A first positional `self` or `cls` is omitted only when the profiler or decorator can verify a method receiver. A same-named business argument on a plain or static function is retained. Review such fields before sharing.

**Partial evidence.** Truncation, unsupported values, cycles and masking can produce `capture_gaps`. A path like `/receipt/note` is relative to one field; `""` is the whole field. Neither a truncated prefix nor a redaction marker is treated as a real difference. A complete sibling such as `/receipt/fee` can still fail the output check. Input and output are scored separately. An older lossy record without path metadata is handled conservatively. To compare the whole result, record a bounded business projection on both sides with the same settings.

**Redaction lifetime.** A recording shares a bounded filter across SDK spans,
copied contexts and joined workers. Once a string is seen under a sensitive
key such as `token` or a custom `redact_keys` name, later echoes are masked.
Strings shorter than four characters match only whole fields; ambiguous
exception text is omitted. This is not a secret scanner. It cannot retroactively
scrub published records or reliably detect secrets in arbitrary text, keys,
filenames or source snippets. Prefer `capture="metadata"` for sensitive workloads.

The automatic profiler does not take extra argument snapshots after
`--io-limit`. To avoid republishing text through another call, it filters
strings from incomplete calls and their descendants. For unsampled returns,
it checks up to 4,096 entries across plain containers without consuming lazy
iterators. The filter holds at most 128 distinct strings per recording. If
its budget is exceeded, later strings are masked conservatively; numeric
siblings remain usable. A masked value is a gap, not an output change.

**Exception cleanup.** Python 3.12+ uses an optional `RERAISE` event for
nested failures when available. Older interpreters or a busy monitor use
the compatibility opcode path for this event only. Explicit `--hits` never
silently falls back: if both general-purpose slots are taken it returns
`MONITORING_BUSY` (exit 2) before the workload starts.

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

<a id="cli"></a>
## 3. CLI / 命令行

```bash
python3 -m tracediff --version
python3 -m tracediff demo --no-open --port 8765
python3 -m tracediff serve --dir .tracediff/traces --port 0
python3 -m tracediff list --dir .tracediff/traces --format json
python3 -m tracediff validate tracediff/demo/fixtures/demo-v1.jsonl
python3 -m tracediff diff demo-v1 demo-v2 --demo --format markdown
python3 -m tracediff diff energy-v1 energy-v2 --demo --format markdown
python3 -m tracediff trends v1 v2 --demo --case chat-normal --limit 20
python3 -m tracediff suite v1 v2 --demo --fail-on error
```

Server commands run until stopped; use separate terminals. With an SDK install use `tracediff` instead of `python3 -m tracediff`. A portable archive accepts the same subcommands. Generate three independent example files in a **new directory** with `python3 -m tracediff.demo demo-files` (SDK or source tree).

- `diff BASE TARGET`: two IDs from the selected catalog, or paths ending in `.jsonl`. `--threshold 20 --min-delta-ms 0`: regress only when the percent **and** absolute increases are strictly greater. `--max-total-ms 400`: fail if target wall time exceeds the absolute budget regardless of relative change.
- `suite BASE_VERSION TARGET_VERSION`: independently select the newest run by timestamp for each case in both versions. Ties break by descending run ID. No version, no shared cases, or a damaged catalog is an input error, not a green build. Default failures: `missing,error,output,warning`. A target-only case is listed as `new`. A missing case can be explicitly permitted with a different rule set. For reproducible CI use a clean, per-build trace directory populated by the same fixtures in both builds.
- `trends BASE_VERSION TARGET_VERSION`: compare the most recent N independent samples per version for exactly one `--case`. Like `suite`, requires **different** version labels (`SAME_VERSION`, exit 2). Reusing a run ID within or across cohorts is invalid (`DUPLICATE_RUN_ID`). If the trace directory contains any invalid, incomplete or duplicate JSONL, the command stops with `CATALOG_ISSUES` instead of silently omitting a sample. `--limit` accepts 1–200 (default 20). `--min-samples` is at least 2 (default 5). All recorded attempts, including errors, enter latency statistics; read error counts alongside the timing signal.
- `--format text|markdown|json`: only the single-pair JSON report includes complete node payloads. The suite JSON contains identifiers, reasons and metrics. Plain or Markdown reports omit raw I/O but are not anonymous.
- `--ignore /input/id --ignore '/output/items/*/timestamp'` skips selected JSON Pointer subtrees while scoring paired records. `*` matches exactly one segment. Escape `~` as `~0` and `/` as `~1`. Quote wildcards in the shell. Rules apply to **all nodes** in this comparison. Missing vs present parent containers remain structural edits at the parent path. Never use ignore rules as redaction.

### Compact execution evidence / 给 Coding Agent 的执行验收

```bash
python3 -m tracediff diff energy-v1 energy-v2 --demo --format impact
# Same evidence and exit 1 when these changes should block a build:
python3 -m tracediff diff energy-v1 energy-v2 --demo --format impact --fail-on error,uncovered,output
```

`diff` and `otel` support `--format impact`. This is a compact JSON projection of the **same** result used by the gate. It keeps counts, versions, node IDs, change locations, uncertainty, selected reasons and latency regressions. It does not transmit data or invoke a model. No raw I/O values, payload field names, stack traces or source snippets are included. Identifiers and filenames can still be sensitive. Treat all labels as data.

- `edits[].observation`: `not_called` for an unseen target, `not_hit` / `partial` / `hit` for observed line coverage, `unknown` for an executed scope with missing line evidence (including non-observable positions, listed as `unknown_lines` when available), `removed` for a removed symbol or `no_target_lines` for deletion-only edits. These are not correctness assertions.
- `findings` prioritizes errors, output changes, code edits with behavioral effects, and relative timing regressions. A code-only change appears in `edits`, not as an invented behavioral change. Up to 40 edits and 40 findings are shown; `omitted` reports additional entries. At most 40 missed target lines are listed per edit; see `missed_count`. Limits never affect gates.
- `sampled_io_nodes` counts functions with a truncated call series on at least one side. `sampled_io` shows up to 40 entries: `base` and `target` are each `[recorded calls, total calls]`, or `null` without a profile. These counts do not guarantee complete return values.
- Check `timing_check`, `not_scored.io` (paired nodes without fully comparable inputs), `not_scored.output` (paired nodes without fully comparable outputs, including execution-only frames, failures and missing returns), `warnings`, and `gate.skipped` before acting. These counters overlap; do not add them. A successful run is not evidence of complete branch coverage or expected output. For exact values inspect the full report locally.

### Comparable timing / 耗时可比性

New Python captures add one optional `measurement` object on `run_end`. A mode difference (including automatic `io_limit` or full SDK `max_chars`) or runtime difference anywhere in the selected samples triggers `CAPTURE_MODE_MISMATCH` or `RUNTIME_MISMATCH`. Different `case_id` values trigger `CASE_MISMATCH` for a pair; trends require a single case and suites pair by case. Unequal metadata availability triggers `MEASUREMENT_MISSING`. The raw times and deltas are still exported; relative node and wall-time checks and P50/P95 signals are marked `incomparable`, not regressions. For mixed cohorts even a single incompatible sample suppresses the timing verdict; start a clean cohort. Errors, output checks, coverage and absolute `--max-total-ms` budgets remain active.

`timing_check.status` is `matched` only for matching full stamps. `unverified` preserves legacy behavior if both sides lack runtime evidence. The engine infers modes from legacy Python profiles where possible. A matched stamp is not proof of equal hardware, input data, workload or background load. Relative-only gates skip incompatible samples without making them fail; check `gate.skipped` or request `incomparable`. The default `suite` policy still blocks warnings, including these mismatches.

两边均无环境字段时保留旧规则，标为 `unverified`；仅一边缺失或场景、采样上限、可见环境不一致时，跳过相对回退检查，不屏蔽错误、输出、未命中改动和绝对时间预算。严格拦截配置差异可使用 `--fail-on latency,total,incomparable`。默认 `suite` 的 `warning` 仍会拦截警告。

### Policy codes

| Command | `--fail-on` list, comma separated |
|---|---|
| diff, otel | `code` (indexed symbol changed), `uncovered` (non-deleted edit not called or any observable edited target line missed with line data), `error` (any target error, even handled), `latency` (node regression), `total` (wall-time regression), `input`, `output`, `removed`, `topology` (any node/edge insertion or deletion), `warning`, `incomparable` (timing mismatch), `ambiguous` (unresolved calls), `skipped` (requested check skipped) |
| suite | All diff rules plus `new` and `missing` at case level |
| trends | `regression` (both P50 and P95), `watch` (one), `insufficient`, `error`, `incomparable`, `skipped` |

`gate.skipped` names **requested** rules without enough evidence for a verdict. Examples: no comparable outputs, no source index, a called edit with unknown line hits, uncertain edges under `topology`, or no adequate cohorts. A known violation takes priority. With `--fail-on output,uncovered,skipped`, either a violation or a skip of either requested check fails CI. `skipped` alone requests no substantive check. It does **not** mean every call was captured: e.g. a sampled prefix can still be compared. To reject limited capture as well, include `warning` or inspect the sample counts separately.

**Strict output example:** `python3 -m tracediff diff base.jsonl target.jsonl --fail-on output,skipped --format json`. A generator that only yields, an unfinished return, a failed or metadata-only call, or a truncated field on a paired business node leaves `output` skipped unless a difference is proven. This holds even if a separate helper returns the same value. Module/class frames and process roots without requested stdout never count as business results. A regular function returning `None` is comparable. To verify yielded data, capture a bounded materialized result with a dedicated SDK span around the iteration; the automatic profiler does not consume generators. Include `error` to block execution failures independently.

`gate.unverified_io` identifies paired nodes missing evidence for requested input/output checks. Each field lists the total `count` and up to 40 node IDs, not the payload. Suite JSON carries the same detail in each affected case. A confirmed change still fails even if other fields are incomplete.

Incompatible source fingerprints (including v0.3.0 vs `source_format: logical-v1`) trigger `SOURCE_INDEX_MISMATCH`. Both engines skip source comparison; the CLI marks requested `code` and `uncovered` checks skipped, not unchanged. Output evidence remains usable. Re-run both versions with the same profiler.

For a paired suite case, `pass` means all requested checks ran without failure, `partial` means some were skipped, `skipped` means all requested checks were skipped, and `fail` takes precedence. New and missing cases retain their own states. Without the `skipped` rule, a skip is not in itself a policy failure. A custom `--fail-on` replaces the defaults.

严格验收示例：`--fail-on error,output,uncovered,skipped`。模块与类体的隐式返回不算业务输出。生成器未记录产出、字段截断时，若无已证实的输出变化，则跳过 `output` 并由 `skipped` 阻断；若同级金额确实变化，就直接报 `output`。不同预算下完整的小字段仍可比较。此规则不能发现未采样的第 9 次调用。若连部分采集都不能接受，加入 `warning`（也会拦截其他警告）。`suite` 自定义策略时记得保留需要的 `missing` 等默认项。

`diff` and `trends` report only unless configured. Exit `0` means success under the active policy; `1` means policy failure; `2` means usage, validation or data errors. Redirect Markdown to CI job summaries only after reviewing identifiers and relative file names. `code` and `uncovered` require source manifests on both sides. With no line data, an executed function has unknown line coverage, not a proven miss. Metadata-only capture deliberately raises a warning and disables I/O scoring: use explicit gates such as `--fail-on missing,error,latency,uncovered` for metadata-only suites. Avoid assuming a green `output` check proves data was recorded.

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
| `GET /api/health` | status, version, watch state if active |
| `GET /api/runs` | metadata list, default pair, indexing issues |
| `GET /api/runs/{id}` | selected full run, not a filesystem path |
| `GET /api/diff?base=demo-v1&target=demo-v2&threshold_pct=20&min_delta_ms=0` | complete report; repeat `ignore` for each path |
| `GET /api/trends?base=v1&target=v2&case=chat-normal&limit=20` | version cohorts and per-node signals |
| `POST /api/preview` | JSON object `{"base": "...JSONL...", "target": "...JSONL..."}`; evaluated in memory; same diff options in query |

Local-only HTTP, no cross-site access, no mutation or script-execution endpoint. The standalone HTML viewer does not run or require these endpoints. Errors use `{"error":{"code":"...","message":"..."}}`. Metadata indexing reads the last line only; selection validates the entire file. When in doubt use `validate` on individual files.

## 6. Practical limits / 边界

- For stored traces and browser imports, TraceDiff v1 JSONL, one complete run per file. The `otel` command separately accepts two OTLP/JSON documents. 5,000 nodes, 32 MiB per file, catalog footer up to 64 KiB, one directory level below the chosen root. Browser preview request limit: 16 MiB including JSON encoding. Use `serve --dir` for larger local files.
- Beyond 16 nodes or 36 edges, the graph starts with one selected node and up to three direct neighbors per side. Search by name or ID; full graph available up to 200 nodes and 400 edges. The table and waterfall remain available. Up to 5,000 emitted edits per field; the drawer shows at most 3,000 aligned rows. Long line sequences fall back to an enclosing replacement. Use full JSON for exact inspection. JavaScript numeric display has finite precision. The standalone viewer rejects unsafe integers; encode very large opaque numeric identifiers as strings.
- No distributed collector, background upload, database, live instrumentation of other processes or semantic LLM verdict. Sampling and interpretation remain under application control.

## 7. Troubleshooting / 排查

| Symptom | Check |
|---|---|
| No new comparison | Check the terminal and the watch status. Syntax errors and a source edit mid-run do not publish a new trace. Run the entry point once without TraceDiff. |
| Unexpected baseline | Use the same `--dir`, `--root`, working directory, input and `--case`. Watch selects the immediately preceding record of this case. Normal browsing prefers a different version. |
| No source or I/O | Re-run both sides with the same `--source` and/or `--io` flags, if appropriate. They do not recover omitted values from old files. |
| Hotspots vary | Compare repeated runs under similar load, use a minimum delta, and verify without line tracing. |
| Port busy | Add `--port 0` and use the printed loopback URL. |
| Stop or reset | Press Ctrl+C. Move your own trace directory aside to start a clean comparison. The profiler does not rewrite tracked files; side effects of the target script are separate. |
