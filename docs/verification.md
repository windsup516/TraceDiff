# Verification / 验收方法

Public examples use fictional business inputs. The electricity bill is computed by running Python; the gateway, 429 and route spans are synthetic. Time values illustrate individual machines and are not a performance promise. See [CI](https://github.com/windsup516/TraceDiff/actions/workflows/ci.yml) for per-commit results.

## Reproduce a functional change

From the repository root with Python 3.10+:

```bash
python3 -m tracediff watch --lines --source --io examples/energy.py
```

1. With a fresh trace directory the first run is the baseline. In the source, change `cents_per_kwh = 50` to `55`. Keep the three readings and the plan fixed. Save, then check **usage_fee**: 3 calls and three output changes. In **invoice**, `price_cents` changes from 12980 to 14180. Restore the original line and check the inverse difference. Stop with Ctrl+C.
2. Compare the bundled records with `python3 -m tracediff diff energy-v1 energy-v2 --demo`. These also contain the algorithm change and a cold edit: 3 changed symbols, 2 changed outputs, `night_rebate` not called. Add `--fail-on uncovered` to get exit 1. The fixture records `peak_wh` 5.934 → 2.045 ms with both outputs equal to 5490. These are two observations, not an estimated speedup.
3. In the checkout example below the incorrect conditional adds 600 cents **only** at exactly 100.00. The shipping step is identified before the downstream total. After the fix all three scenarios pass.

```bash
python3 -m examples.checkout --with-fix
python3 -m tracediff suite baseline candidate --dir .tracediff/checkout
# Expected exit 1. Continue with:
python3 -m tracediff suite baseline fixed --dir .tracediff/checkout
# Expected exit 0.
python3 -m tracediff otel examples/otel/before.json examples/otel/after.json --io --format text
# Route: +12 ms, +60%. One new step. Two output drifts.
```

<a id="execution-evidence"></a>
## Execution evidence / 执行证据验收

Run these tests from the source tree with pytest. They exercise real captures in temporary directories, including `--lines` and, on Python 3.12+, `--hits`.

```bash
python3 -m pytest -q tests/integration/test_execution_scopes.py tests/sdk/test_capture_evidence.py
```

| 操作 | 验收标准 |
|---|---|
| 将 `def price(r=rate)` 移过 `rate=6` | 返回 50 → 60，函数 ID 稳定，版本指纹变化，`code` 失败 |
| 修改默认值、装饰器或类属性 | 命中所属的外层或类体，不把定义事件当作函数体执行。不可观测的行标记为未知 |
| 普通函数 `cls=5 → 6` | 有输入变化，不再提示「同输入不同输出」 |
| 相同 120 字符串、SDK 预算 64 与 256 | 无输出漂移；耗时不可比；严格检查因 `skipped` 退出 1 |
| 同时修改未截断的金额 | 仅金额产生输出变化，`output` 失败优先于跳过 |
| 生成器只修改 `yield` 值 | 不声称采到了产出；`output` 跳过，`output,skipped` 退出 1；正常函数返回 `None` 可比 |

## Execution fidelity and command adapters / 跨运行时复测

```bash
python3 -m pytest -q tests/integration/test_execution_fidelity.py tests/integration/test_command.py tests/integration/test_otel.py tests/integration/test_cli_api.py
python3 -m tracediff trends v1 v1 --demo --case chat-normal --fail-on regression,insufficient,skipped
# Expected SAME_VERSION, exit 2, never a stable verdict.
```

The Python tests compare native and profiled imports, including an adjacent `json.py`, a `PYTHONPATH=src` layout and isolated Python. They distinguish explicit line joins from cosmetic changes and verify error and missing-output policies. The frontend suite checks the actual duplicate-line traces against Python and uses seeded text and fingerprint sequences to compare ranges and tie breaking. See the [acceptance table](architecture.md#comparison-acceptance-matrix).

### Argument and launch fidelity / 参数与启动行为

```bash
python3 -m pytest -q tests/profiling tests/integration/test_argument_lifetime.py \
    tests/integration/test_execution_fidelity.py tests/integration/test_redaction_scope.py \
    tests/integration/test_hits.py
```

Run on each supported interpreter. Tests compare native and recorded stdout,
exit codes and a single-write marker. A controlled clock independently checks
self time, child time, recursive calls and excluded suspension intervals.

| Scenario | Required result |
|---|---|
| Rebind or delete a parameter, including a nested or sibling closure | The target sees the same release order as native Python. When input capture is skipped, a verified numeric drift still fails `output`. |
| A suspended closure mutates an argument on CPython 3.10 | One process-only record, `LIFETIME_UNCERTAIN`, no captured stdout. `output,uncovered,skipped` fails for missing evidence. Other supported versions keep the function profile. |
| Combined module switches, dash-prefixed name, extra import root, exit 7 | Keep script arguments, import the expected module, exit 7 and publish one failed run. Do not re-enable ignored environment paths. |
| An unsampled numeric batch followed by an unrelated label | Keep the label visible. Mask forwarded synthetic markers in ordinary, cyclic and oversized containers, including markers in the middle. |
| Both general-purpose monitoring slots busy | Explicit `--hits` reports `MONITORING_BUSY` without running the script. Only the optional exception observer may fall back. |

For a native child test, run each implementation normally first, then through `exec`. The same program with the same inputs must have identical stdout. Keep build and measurement separate:

```bash
node examples/steps/checkout.mjs baseline
go build -o bill examples/steps/checkout.go
./bill candidate
python3 -m tracediff exec --dir .tracediff/polyglot --case cart --label before --steps --io -- node examples/steps/checkout.mjs baseline
python3 -m tracediff exec --dir .tracediff/polyglot --case cart --label after --steps --io -- ./bill candidate
python3 -m tracediff suite before after --dir .tracediff/polyglot --fail-on missing,error,output,skipped
# Expected exit 1: 10000 → 10600 cents, shipping changed first.
python3 -m tracediff exec --dir .tracediff/polyglot --case cart --label fixed --steps --io -- ./bill baseline
python3 -m tracediff suite before fixed --dir .tracediff/polyglot --fail-on missing,error,output,skipped
# Expected exit 0. Timings may differ across programs.
```

Open `python3 -m tracediff serve --dir .tracediff/polyglot --port 0` and select `before` and `after`. Confirm `shipping` has the same amount but different fee, `invoice` has changed input, and the process root contributes neither a sampled input nor a business return. Import those two JSONL files into the matching offline HTML and check the same evidence. For the Node-only variant see [the guide](guide.md#exec).

Without either toolchain, open **DEMO → Cross-language checkout** or run `python3 -m tracediff diff cart-node cart-go --demo --fail-on output,skipped` (exit 1). These are measured example runs with pinned display metadata, not a speed benchmark. Very short steps can round to 0 µs. When checking [the schema](schema.json) with a JSON Schema library, parse **both** the schema and data with decimal precision (e.g. `json.loads(text, parse_float=Decimal)`). Binary floats can spuriously reject valid multiples of 0.001 ms.

## Engineering checks

The concurrency regression suite also checks forked SDK/profiler processes,
copied `contextvars`, cancellation during an open span, short writes, lazy
container inputs and asynchronous exception cleanup. It compares profiled
stdout and exit status with native execution before accepting a trace.

The trust-boundary regression suite additionally checks that a value captured
under a credential-like field cannot reappear in a later sibling node,
propagating exception, sampled tail or escaped `KeyError` representation. It
also checks non-Latin explicit redaction keys and shared redaction state across
joined threads. These checks validate absence of synthetic markers in the
published JSONL; they do not detect secrets that were never associated with a
redaction key.

Install development tooling as in [CONTRIBUTING.md](../CONTRIBUTING.md). Python tests run on 3.10 through 3.14; CI uses Ubuntu and a minimum 85% Python statement coverage. The local release checks use macOS arm64. The tests cover status precedence, strict threshold edges, graph cycles and renames, JSON/text operations, capture boundaries, asynchronous isolation, script failures, same-second saves, recursive timings, repeated calls, multiple files, OTLP, API, suites, and portable builds.

```bash
make check
make ui
cd frontend
npx playwright install chromium
npm test
```

The Chromium suite follows a real local import through two saves, pauses and resumes the view, browses a 1,500-node fixture, exercises a narrow viewport, inspects per-call timelines and checks exports. It compares complete JSON reports from both engines for the electricity, checkout, gateway and 429 pairs with no external resource requests from the standalone viewer. This is a contract check on specific fixtures, not a claim that every browser and input will behave identically.

<a id="profile-cost"></a>
## Profiler overhead and timing mismatch

Run `python3 -m scripts.benchmark_profile --iterations 100000 --repeats 5` from the source tree. It starts fresh interpreters, rotates mode order, discards one warmup per mode and reports all measurements. The workload times the function call itself using `perf_counter_ns`, not TraceDiff's adjusted self-time estimate or interpreter startup. Each captured run uses `--io`. On Python below 3.12 the script omits `--hits`.

One macOS arm64 / CPython 3.12.13 run, 100,000 integer additions:

| Mode | Median ms | What was recorded |
|---|---:|---|
| Native | 1.413 | Workload clock only |
| Function | 2.841 | Function profile and sampled I/O |
| `--hits` | 2.825 | Function profile, sampled I/O and line presence |
| `--lines` | 93.452 | Function profile, sampled I/O, line counts and line timings |

The small difference between function-only and presence-only is noise, not a speedup claim. This benchmark favors one hot loop. Call-heavy programs, many distinct lines and large I/O can behave very differently. The script also checks that the observed lines of this workload agree and that the cross-mode comparison flags a mismatch, not a regression. There is no hardware-dependent timing assertion in CI.

```bash
python3 -m pytest -q tests/engine/test_measurement.py tests/integration/test_measurement_cli.py
python3 -m pytest -q tests/integration/test_otel.py tests/integration/test_hits.py tests/integration/test_impact.py
python3 -m pytest -q tests/integration/test_io_limit.py tests/integration/test_suite.py
```

The OTLP tests change the order independently of the output. An unchanged pair must not trip input/output checks. One changed result must trip exactly the output check. Duplicate inputs without distinguishing context must not be aligned by their outputs. Test the real checkout as above to ensure the six-yuan error is still caught.

The [sampling tests](../tests/integration/test_io_limit.py) use 12 calls, perturb only call 9, and compare the default first 8 with `--io --io-limit 12`. Expect a capture warning with the default, one real drift with the extended budget on both sides, and no fabricated tail removals when only the budget changes. Generator and suspended returns must not be treated as JSON nulls. Run `diff demo-v1 demo-v2 --demo --fail-on uncovered,skipped` with the TraceDiff CLI: these SDK traces lack a Python source index, so the strict policy should exit 1 with `uncovered` skipped.

## SDK cost example

`python3 -m scripts.benchmark --runs 200` on macOS arm64, Python 3.12.13. Eight small sequential calls per run, 128 characters per input, five warmups per mode. Whole-loop wall time **including** synchronous file publication, excluding subsequent file cleanup. This measures the SDK, not the automatic profiler or the browser.

| mode | P50 ms | P95 ms | last file bytes |
|---|---:|---:|---:|
| plain | 0.0003 | 0.0003 | 0 |
| disabled | 0.0239 | 0.0296 | 0 |
| metadata | 0.3593 | 0.4136 | 2829 |
| full | 0.5081 | 0.5752 | 3688 |

本机验证不代表生产 SLA。用 `--runs`、`--nodes`、`--chars` 调整样本量、节点数和输入长度。在目标主机用实际负载测试采集开销；自动分析尤其是 `--lines` 可能明显改变运行时间。对优化结论应在关闭分析器后独立复测。
