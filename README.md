**English** · [简体中文](README.zh-CN.md) | [Step timings](https://windsup516.github.io/TraceDiff/field/#view=time&lang=en) · [Offline HTML](https://github.com/windsup516/TraceDiff/releases/latest/download/TraceDiff.html)

# TraceDiff — Step timings by version

Run two versions of your program with the same input. See **which functions or steps got faster or slower, and by how much**. Use the call graph to compare inputs, outputs and call counts, then check which edited Python lines ran.

From the repository root, compare two [simulated API gateway runs](https://windsup516.github.io/TraceDiff/?demo=gateway&lang=en) with Python 3.10+. No installation or API key needed.

```bash
python3 -m tracediff diff demo-v1 demo-v2 --demo --format impact
```

The request took **12% longer** (200 → 224 ms), but **routing took 60% longer**. Here’s the router entry in the JSON `findings` array:

```json
{
  "node_id": "router",
  "reasons": [
    "parents_changed",
    "latency_regressed"
  ],
  "delta_ms": 12.0,
  "delta_pct": 60.0
}
```

Omit `--format impact` to see the timing table. The extra 24 ms splits evenly: **12 ms for a new rate limiter** and **12 ms more for routing (20 → 32 ms)**. Inference stayed at 170 ms despite a change of model and provider. [Measure your own program](#measure-your-program).

## Measured example: a search index upgrade

In a separate experiment, we used the Python SDK to time a local BM25 index over 1,014 FastAPI documentation files. After a Python-Markdown upgrade from 3.5.2 to 3.9, all 64 queries returned the same rankings, but **median time to update and query the index rose by 116.3%**.

| P50 (ms) | Before | Upgrade | Δ ms | Fixed |
|---|---:|---:|---:|---:|
| **Total** | **167.450** | **362.201** | **+194.751** | **169.596** |
| **Reindex** | **0.349** | **170.571** | **+170.222** | **0.507** |
| Merge postings | 97.956 | 118.213 | +20.257 | 95.301 |
| Cache keys | 28.543 | 31.658 | +3.115 | 28.416 |
| Heading metadata | 3.499 | 4.253 | +0.754 | 4.274 |
| 64 queries | 9.310 | 9.369 | +0.059 | 9.196 |

Reindexing took an extra **170.222 ms**. The first output change was upstream: two new heading fields invalidated **9,957** cache entries. Excluding those unused fields from the cache key cut the rebuild to **4** sections.

[Compare P50/P95 after the fix](https://windsup516.github.io/TraceDiff/field/#view=time&mode=fixed&lang=en) · [Method and raw data](docs/index-regression.md#english) · [Download replay kit](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0-field-kit.zip)

[![Execution graph: heading metadata changed upstream of cache keys, invalidation and reindexing](docs/screenshots/index-rebuild-en.png)](https://windsup516.github.io/TraceDiff/field/#view=map&lang=en)

The table uses 60 warm-cache runs per version, including SDK overhead but excluding loading and rendering. Total time was measured separately, not summed from step medians. The graph shows a separate pair of runs.

## Measure your program

Run locally from a clone or install with `python3 -m pip install .`. No database or third-party runtime packages. Prefix the commands below with **`python3 -m tracediff`** or [`python3 TraceDiff-0.4.0.pyz`](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0.pyz). On Windows, `py -3` can replace `python3`.

| Goal | Command and capture scope |
|---|---|
| [Python functions](docs/guide.md#profile) | `watch main.py` measures time and calls on save. Use `run main.py` for a single run. Add `--hits` (3.12+) for line hits or `--lines` for line timing. |
| [Any command](docs/guide.md#exec) | `exec -- ./app` records **process time and exit status only** by default. Add `--stdout json` or `--stdout text` before `--` to compare output. |
| [Named steps](docs/guide.md#exec) | `exec --steps --io -- ./app` reads timings, dependencies and I/O **reported by the program**. |
| [Existing spans](docs/guide.md#otel) | `otel before.json after.json --io` compares two complete OTLP/JSON traces, including explicitly recorded I/O. |
| [APIs and agents](docs/guide.md#sdk) | `serve --port 0` opens records from the [Python SDK](examples/quickstart.py) or [ASGI sampler](docs/guide.md#asgi). Keep each step's `node_id` stable. |
| [CI and trends](docs/guide.md#cli) | `suite v1 v2` pairs test cases. Use `trends v1 v2 --case my-app` for P50/P95 across repeated runs. |

Run `python3 -m tracediff exec -- ./app` before and after editing, replacing `./app` with your command. The second run compares against the previous one automatically. If the command itself changes, set the same `--case my-app` before `--` in both runs.

- **Choose two runs:** `diff` takes run IDs (first column of `python3 -m tracediff list`) or JSONL paths. Version names set with `--label` are for `suite` and `trends`.
- **Dashboard:** run `python3 -m tracediff` or drop two JSONL files into the offline viewer. The HTML file never runs your program.

<details>
<summary><strong>Python: edit a function and see the bill change</strong></summary>

```bash
python3 -m tracediff watch --lines --source --io examples/energy.py
```

In [energy.py](examples/energy.py), change `cents_per_kwh = 50` to `55` and save. Inspect **usage_fee → Output**, then **invoice → Output**. The three calls add ¥4, ¥5 and ¥3 respectively, raising the bill from ¥129.80 to ¥141.80. Restore `50` and press Ctrl+C. Saving reruns the script even when the dashboard is paused, so choose a repeatable test.

The [bundled Python comparison](https://windsup516.github.io/TraceDiff/?demo=compute&lang=en) includes two more edits: `peak_wh` took 5.934 → 2.045 ms with the same result, while `night_rebate` never ran. Try `python3 -m tracediff diff energy-v1 energy-v2 --demo --format impact`: three edits, two output changes and one uncalled function.

![Python changes, line hits, output samples and caller timing](docs/screenshots/charge-en.png)

</details>

<details>
<summary><strong>Node.js → Go: catch a change in shipping fees</strong></summary>

[View the recorded pair](https://windsup516.github.io/TraceDiff/?demo=cart&lang=en) without either toolchain, or record the [Node.js](examples/steps/checkout.mjs) and [Go](examples/steps/checkout.go) implementations yourself. Both write step events.

```bash
go build -o bill examples/steps/checkout.go
python3 -m tracediff exec --case cart --label before --steps --io -- node examples/steps/checkout.mjs baseline
python3 -m tracediff exec --case cart --label after --steps --io -- ./bill candidate
python3 -m tracediff suite before after --fail-on missing,error,output,skipped
```

Expected exit **1**: at exactly ¥100, `shipping` changes `/fee_cents` from 0 to 600 and `invoice` rises to ¥106. [Verify the fix](docs/verification.md#execution-fidelity-and-command-adapters--跨运行时复测) or [use Node.js only](docs/guide.md#exec). Process time includes startup and waits; it is not a language benchmark.

</details>

<details>
<summary><strong>CI: verify a failure, then its fix</strong></summary>

```bash
python3 -m examples.checkout --with-fix
python3 -m tracediff suite baseline candidate --dir .tracediff/checkout
python3 -m tracediff suite baseline fixed --dir .tracediff/checkout
```

The candidate fails only `exact-limit` (exit **1**). Run the last command separately if your shell stops on errors: all three cases pass (exit **0**). Invalid comparison arguments or data return **2**. Add `--fail-on latency` to the opening gateway command to reject the slower router even though the total increase is below 20%.

</details>

<details>
<summary><strong>How to read timings, missing evidence and CI results</strong></summary>

1. **Compare like with like.** Different cases, capture modes or recorded environments can suppress relative timing checks. Use `--fail-on incomparable`. Unverified does not mean matched.
2. **Check the sample size.** Python `--io` captures the first eight calls per function by default. Use the same `--io-limit` on both runs (1–128). Inspect `sampled_io`.
3. **Check what ran.** A definition, class body and function call are separate events. Unknown line hits are not misses. Automatic profiling covers the main thread and statically discovered local Python files, not worker or GPU internals.
4. **Check what was recorded.** Truncated values and unrecorded generator yields cannot establish equality. `--fail-on error,output,uncovered,skipped` also blocks requested checks lacking evidence. Partial sampling need not trigger `skipped`.
5. **Check identity.** OTLP prefers stable IDs. Ambiguous retries remain unresolved rather than being paired by position.
6. **Separate self time from inclusive time.** Self time excludes tracked child calls. Line tracing adds overhead. Repeat runs and set both `--threshold` and `--min-delta-ms` to filter noise.

[Capture limits](docs/guide.md#profile) · [Evidence tests](docs/verification.md#execution-evidence) · [CI policies](docs/guide.md#cli)

</details>

## More examples and documentation

[Releases](https://github.com/windsup516/TraceDiff/releases/latest) · [429 fallback](https://windsup516.github.io/TraceDiff/?demo=429&lang=en) · [Parallel retrieval](examples/async_agent.py) · [Starter kit](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0-starter.zip)

**When to use it.** Use [cProfile](https://docs.python.org/3/library/profile.html) to find Python hotspots and [Langfuse](https://github.com/langfuse/langfuse), [Opik](https://github.com/comet-ml/opik) or [Phoenix](https://github.com/Arize-ai/phoenix) for broader AI observability. Use TraceDiff to review one change locally: compare the execution graph, timing waterfall, field-level I/O and edited lines together.

**Privacy.** Python profiling saves source text and I/O only on request. The SDK records I/O by default; use `capture="metadata"` for sensitive workloads. Review traces before sharing and keep `.tracediff/` out of Git.

[Guide](docs/guide.md) · [Architecture](docs/architecture.md) · [Schema](docs/schema.json) · [Verification](docs/verification.md) · [CI](https://github.com/windsup516/TraceDiff/actions/workflows/ci.yml) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [MIT](LICENSE) · [Third-party notices](tracediff/static/THIRD_PARTY_LICENSES.md) · [Inter](tracediff/static/INTER-LICENSE.txt)
