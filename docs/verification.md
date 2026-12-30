# Verification notes / 验收记录

Local macOS arm64 checks for the v0.1.0 source. This is not a claim about a live customer deployment or a hosted CI run.

## Reproduce

```bash
python3 -m pytest -q --cov=tracediff --cov-report=term
python3 -m examples.checkout --with-fix
python3 -m tracediff suite baseline candidate --dir .tracediff/checkout
# Expected exit 1. Continue with:
python3 -m tracediff suite baseline fixed --dir .tracediff/checkout
python3 -m scripts.benchmark --runs 200
python3 scripts/portable.py
```

- TDD: 65 original acceptance cases were written before importing any implementation. The first run failed all 65 with `ModuleNotFoundError: No module named 'tracediff'`. After implementation the original cases and the added regression tests passed.
- UI: the browser suite exercises offline graph loading, P95 and waterfall, IO ignores, error stack and removed paths, threshold boundaries, run selection, import, export, invalid file handling, filtering, inspection leads, language, theme and phone-width layout. Initial export test targeted an exact text node including help text. It was corrected to target the accessible Markdown button; the downloaded file was read and checked for absence of raw stack text.
- Release: the zipapp test uses an isolated interpreter outside the checkout and requests its local HTML, assets and APIs. The wheel was installed without dependencies in a clean environment, then used to trace, read, compare and serve two local requests.
- Checkout: amount `100.00`, bad result `106.00`, lead `shipping`, faulty view `/fee_cents: 0 → 600`. Below and above the boundary are unchanged. Corrected run passes all three cases.
- Optional framework smoke: an installed wheel wrapped FastAPI 0.170.5 on Uvicorn 0.58.0 with 8 local clients. There were 40 distinct completed runs with a parent and one child each: 36 streamed responses with status 200 and 4 intentional status 503 responses. All four returned failures were marked. In metadata mode, node inputs/outputs were null and the query marker was absent. These optional packages are not runtime dependencies.
- A long-lived context test found per-scope ContextVars accumulating. Using a single context-local stack reduced the recorded growth from 200 per 200 dynamic scopes to one variable after 10,000 dynamic scopes.

## Local cost example

Output of `python3 -m scripts.benchmark --runs 200` on this machine (Python 3.13.13, 8 sequential tiny nodes per run, 128 characters per input, 5 warmup runs per mode). These are whole-loop wall-clock times including synchronous file publication, not timing guarantees.

| mode | P50 ms | P95 ms | last file bytes |
|---|---:|---:|---:|
| plain | 0.0004 | 0.0004 | 0 |
| disabled | 0.0255 | 0.0272 | 0 |
| metadata | 0.3737 | 0.4573 | 2686 |
| full | 0.5250 | 0.6725 | 3545 |

The microbenchmark uses small values in the local temporary directory. Large payloads, disk type, contention, node count and exceptions materially change overhead. Measure the intended host before deciding on sample rate and retention.

## 中文说明

此处是本机测试记录，不是生产 SLA。可用 `--runs`、`--nodes` 和 `--chars` 调整压测参数。四组分别为裸函数、禁用采集、仅元数据和完整采集。请在自己的文件系统和负载下重测；开展真实采集前，应明确数据范围、读写权限和保留周期。远程 CI、Windows/Linux 真机和长期生产运行仍需独立验证。
