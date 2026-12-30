# Local data handling / 本地数据说明

TraceDiff is a developer tool for trusted local users. It has no user accounts or remote authentication. The built-in server binds to IPv4 loopback. Do not forward its port to an untrusted network, expose it as a shared service, or use the Vite development server in production.

- `run` and `watch` execute your Python entry point with the permissions of your account. `watch` repeats it after local source saves. Use a reproducible test entry with disposable inputs. Pausing the browser view is not a stop signal. Ctrl+C stops watching. The web server provides no command-execution API.
- Automatic profiling defaults to relative file names, function names, per-line fingerprints, timing, error types and call relationships. Fingerprints are not anonymization. `--source` saves source snippets from indexed files, including unexecuted functions. `--io` saves sampled arguments, results and error details. It keeps the first 8 calls per function by default; `--io-limit` (1–128, requires `--io`) may expose more private data and increase file size. A smaller comparison prefix does not erase the longer raw sample. Neither flag redacts arbitrary source text. The script's own terminal output is independent. SDK environment switches do not disable the CLI profiler.
- Python recordings include collection mode, I/O and line timing flags, interpreter implementation and version, OS family and architecture. These are cohort hints, not a machine identifier. TraceDiff does not add a hostname, account, executable path, environment dump or raw command line. The `impact` format omits raw I/O, field paths, source text and exception details; inspect labels, IDs, and relative filenames before sharing.
- The HTML viewer reads the files you select in browser memory. It does not post them to GitHub or use analytics. Loading the online demo still requests the page from GitHub Pages. For sensitive files use the downloaded HTML offline in a trusted browser. Only theme/language preferences are saved by the viewer. The loopback dashboard instead sends preview files to its local Python process.
- OTLP imports retain service and span labels, timing, relationships and error status, not arbitrary attributes. Only `--io` reads explicit payload attributes. Handle the original exported files as private data.
- The regular SDK defaults to **full** capture. Use `capture="metadata"` or `TRACEDIFF_CAPTURE=metadata` to suppress input, output, tags, exception messages and stacks. Explicit SDK options override environment defaults. Names, version, case, node IDs, timing and error types remain. Avoid private values in any label.
- The ASGI wrapper defaults to metadata mode. It never reads HTTP header values, paths, query strings or body content. Nested decorators in full mode still see their own arguments.
- Known credential-like dictionary keys are masked on a best-effort basis. Supply extra exact key names with `redact_keys`. Do not rely on this for free text, encoded values, exception strings, filenames or model prompts. Imported files are assumed already sanitized.
- Full records may include `capture_gaps` with field names or array indices and the SDK snapshot budget. A missing value does not make its key private. Do not put secrets in dictionary keys.
- `--ignore` only adjusts scoring. It does **not** erase data. Full JSON reports contain original records. Markdown summaries can still include version, case, node and function identifiers, paths and line numbers. Inspect exports before sharing.
- Local files are not encrypted by TraceDiff. Choose a directory private to your OS account, use disk encryption and retain only needed runs. No automatic purging or background upload runs. Temporary files left after a crash may also contain data.
- `TRACEDIFF_DISABLED=1` disables new SDK captures. It does not delete old files. Stop the writer before moving or deleting a trace directory. Keep the server off while sharing a machine with untrusted users.
- Prefer controlled staging or sampled integration. TraceDiff uses synchronous file writes and is not a hardened public ingestion endpoint. Test with your actual payloads and service latency targets.

## 中文摘要

采集记录包含模式、解释器版本、系统平台和架构，不写入主机名和环境变量。自动分析默认不存源码正文和 IO；`--source` 会记录未执行分支的源码片段，`--io` 会记录部分参数、结果与报错，默认每个函数前 8 次。用 `--io-limit` 增加上限会保存更多原始数据；缩小对比范围不会删除已经保存的数据。watch 保存后会真正重跑，暂停页面更新不等于停止执行。普通 SDK 默认记录输入输出；涉及敏感请求时请用 `capture="metadata"`，并把版本、场景、标签和节点名称设计成非敏感标识。`capture_gaps` 可能含原始字段名，不要用隐私数据作键名。字段忽略不是脱敏，导入内容不会再次清洗。原始日志、临时文件、完整 JSON 和异常栈均视为私密数据。不要公开端口；数据由本机用户自行管理、归档和清理。设置 `TRACEDIFF_DISABLED=1` 可以停止新采集，旧记录不受影响。

## Reporting

Use the repository's private security reporting channel if enabled, or contact a maintainer privately. Share minimal synthetic traces and reproduction steps, never customer data or live credentials.
