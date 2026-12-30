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

## Engineering checks

Install development tooling as in [CONTRIBUTING.md](../CONTRIBUTING.md). Python tests run on 3.10 through 3.14; CI uses Ubuntu and a minimum 85% Python statement coverage. The local release checks use macOS arm64. The tests cover status precedence, strict threshold edges, graph cycles and renames, JSON/text operations, capture boundaries, asynchronous isolation, script failures, same-second saves, recursive timings, repeated calls, multiple files, OTLP, API, suites, and portable builds.

```bash
make check
make ui
cd frontend
npx playwright install chromium
npm test
```

The Chromium suite follows a real local import through two saves, pauses and resumes the view, browses a 1,500-node fixture, exercises a narrow viewport, inspects per-call timelines and checks exports. It compares complete JSON reports from both engines for the electricity, gateway and 429 pairs with no external resource requests from the standalone viewer. This is a contract check on specific fixtures, not a claim that every browser and input will behave identically.

## SDK cost example

`python3 -m scripts.benchmark --runs 200` on macOS arm64, Python 3.12.13. Eight small sequential calls per run, 128 characters per input, five warmups per mode. Whole-loop wall time **including** synchronous file publication, excluding subsequent file cleanup. This measures the SDK, not the automatic profiler or the browser.

| mode | P50 ms | P95 ms | last file bytes |
|---|---:|---:|---:|
| plain | 0.0003 | 0.0003 | 0 |
| disabled | 0.0232 | 0.0263 | 0 |
| metadata | 0.3538 | 0.4538 | 2686 |
| full | 0.5138 | 0.6391 | 3545 |

本机验证不代表生产 SLA。用 `--runs`、`--nodes`、`--chars` 调整样本量、节点数和输入长度。在目标主机用实际负载测试采集开销；自动分析尤其是 `--lines` 可能明显改变运行时间。对优化结论应在关闭分析器后独立复测。
