# Local data handling / 本地数据说明

TraceDiff is a developer tool for trusted local users. It has no user accounts or remote authentication. The built-in server binds to IPv4 loopback. Do not forward its port to an untrusted network, expose it as a shared service, or use the Vite development server in production.

- The regular SDK defaults to **full** capture. Use `capture="metadata"` or `TRACEDIFF_CAPTURE=metadata` to suppress input, output, tags, exception messages and stacks. Explicit SDK options override environment defaults. Names, version, case, node IDs, timing and error types remain. Avoid private values in any label.
- The ASGI wrapper defaults to metadata mode. It never reads HTTP header values, paths, query strings or body content. Nested decorators in full mode still see their own arguments.
- Known credential-like dictionary keys are masked on a best-effort basis. Supply extra exact key names with `redact_keys`. Do not rely on this for free text, encoded values, exception strings, filenames or model prompts. Imported files are assumed already sanitized.
- `--ignore` only adjusts scoring. It does **not** erase data. Full JSON reports contain original records. Markdown summaries still include version and node identifiers. Inspect exports before sharing.
- Local files are not encrypted by TraceDiff. Choose a directory private to your OS account, use disk encryption and retain only needed runs. No automatic purging or background upload runs. Temporary files left after a crash may also contain data.
- `TRACEDIFF_DISABLED=1` disables new SDK captures. It does not delete old files. Stop the writer before moving or deleting a trace directory. Keep the server off while sharing a machine with untrusted users.
- Prefer controlled staging or sampled integration. TraceDiff uses synchronous file writes and is not a hardened public ingestion endpoint. Test with your actual payloads and service latency targets.

## 中文摘要

普通 SDK 默认记录输入输出；涉及敏感请求时请用 `capture="metadata"`，并把版本、场景、标签和节点名称设计成非敏感标识。字段忽略不是脱敏，导入内容不会再次清洗。原始日志、临时文件、完整 JSON 和异常栈均视为私密数据。不要公开端口；数据由本机用户自行管理、归档和清理。设置 `TRACEDIFF_DISABLED=1` 可以停止新采集，旧记录不受影响。

## Reporting

Use the repository's private security reporting channel if enabled, or contact a maintainer privately. Share minimal synthetic traces and reproduction steps, never customer data or live credentials.
