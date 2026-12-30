<div align="center">
  <img src="frontend/public/mark.svg" width="58" alt="TraceDiff">
  <h1>TraceDiff</h1>
  <p><strong>像看代码 Diff 一样，读懂系统运行时的变化。</strong><br>
  Diff the execution, not just the code.</p>
  <p><b>Python 3.10+</b>　·　<b>Zero runtime dependencies</b>　·　<b>Offline</b>　·　<b>MIT</b></p>
  <p><a href="#start">快速开始</a>　·　<a href="#checkout">真实计算案例</a>　·　<a href="#ci">CI</a>　·　<a href="#english">English</a>　·　<a href="docs/guide.md">Reference</a></p>
</div>

![TraceDiff · 网关升级，路由耗时增加 60%，模型输出两个字段变化](docs/screenshots/overview-zh.png)

**上线前总耗时只增加 12%，为什么路由慢了 60%？同样的模型输入，究竟是哪个字段变了？** TraceDiff 对齐两次本地运行，找出变更节点、上下游关系、输入输出和耗时差异。你不需要为一次回归排查先搭一套监控平台。

<a id="start"></a>
## 一条命令启动

在克隆或解压后的仓库根目录，使用 Python 3.10 或更新版本：

```bash
python3 -m tracediff demo
```

macOS 也可双击 [TraceDiff.command](TraceDiff.command)，自动选择空闲端口。仅有单文件包时，运行 `python3 TraceDiff-0.1.0.pyz demo` 即可。

默认命令让浏览器自动打开 [127.0.0.1:8765](http://127.0.0.1:8765/)。Windows 可用 `py -3 -m tracediff demo`。端口已占用时加 `--port 0`；不自动打开浏览器加 `--no-open`。用 Ctrl+C 停止。

**无需 pip、Node.js、Docker、数据库、模型密钥或外网**。前端和字体已经随代码打包。只有修改前端时才需要 Node.js。

| 入口 | 能直接验证什么 |
|---|---|
| 网关升级 | 200 → 224 ms；新增 12 ms 网关，路由 20 → 32 ms；点「模型推理」查看两个变化字段 |
| DEMO → 429 降级 | 查看错误栈、降级响应和未执行的路由/推理。更快不一定代表更好 |
| 优先排查 | 定位错误、最大绝对耗时回退和已记录输入相同但输出不同的节点 |
| 耗时瀑布 | 对齐请求起点，看到并行、嵌套和等待，不把各节点耗时相加 |
| 趋势分析 | 同一场景取两版各最近 N 次运行，比较 P50、P95、样本数、失败数 |
| 导入 JSONL / 导出报告 | 两份本地文件临时对比；Markdown 不含 IO 正文，JSON 含完整记录 |

演示数据是**确定性模拟数据**，不会访问真实模型。右上角可以切换中英文、深浅色。

<details>
<summary>展开查看：逐字段 Diff、429 与异常栈</summary>

![输出逐字段变化和忽略规则](docs/screenshots/io-zh.png)
![A rate limit triggers a fallback](docs/screenshots/fallback-en.png)
![Captured exception in the selected node](docs/screenshots/error-en.png)

</details>

<a id="checkout"></a>
## 实际案例：一次多收 6 元的运费回归

[结算样例](examples/checkout.py) 运行的是实际 Python 价格计算逻辑，不读取预制结论。用整数分表示金额，分别覆盖低于、等于、高于 100 元的订单。候选版本把包邮条件从 `>=` 误写成 `>`。

```bash
python3 -m examples.checkout --with-fix
python3 -m tracediff suite baseline candidate --dir .tracediff/checkout
```

第二条命令**预期退出 1**。只有恰好 100 元时才会错误收取 600 分。运费节点输入没变、输出变了，订单总额随后跟着变。输出应包含：

```text
Case         State  Failed checks  Inspect first
above-limit  pass   —              —
below-limit  pass   —              —
exact-limit  fail   output         shipping
3 cases · 1 failed
```

```bash
python3 -m tracediff suite baseline fixed --dir .tracediff/checkout
python3 -m tracediff serve --dir .tracediff/checkout
```

第一条预期退出 0。看板上选择 `exact-limit` 场景的 `baseline` 和 `candidate`，点击运费计算，可核对 `/fee_cents: 0 → 600`。这是可复现的故障示例，不是某线上商户的数据。

## 接入自己的 Python 项目

在目标项目的虚拟环境中安装本仓库（从本仓库根目录执行 `python3 -m pip install .`），或者直接在本仓库根目录运行以下代码。

```python
from tracediff import trace_node, trace_run

@trace_node("Normalize", node_id="normalize")
def normalize(text, *, trim):
    return text.strip() if trim else text

for version in ("v1", "v2"):
    with trace_run(version, case_id="message", strict=True):
        message = normalize(" Hello ", trim=(version == "v2"))
        with trace_node("Render", node_id="render", parent_id="normalize") as span:
            span.set_input(message)
            span.set_output({"text": message})
```

```bash
# 在采集时的工作目录中执行
python3 -m tracediff list
python3 -m tracediff serve
```

- **一次请求一个 `trace_run`。** 单独使用 `@trace_node(name="...", version="v1")` 也可自动创建运行。
- **跨版本稳定、运行内唯一的 `node_id`。** 不用 UUID 对齐节点。插入网关不会让后续节点全部消失。
- 嵌套调用自动关联父级；平级流水线显式写 `parent_id`，多分支汇合用 `depends_on`。见[异步示例](examples/async_agent.py)。
- 默认目录 `.tracediff/traces`。用 `directory=` 或 `TRACEDIFF_DIR` 更改；读端用 `--dir` 指向一致的目录。
- FastAPI / Starlette 等应用可以直接套用[纯 ASGI 中间件](docs/guide.md#asgi)，支持采样，默认只保留元数据。

<a id="ci"></a>
## 把回归检查放在合并之前

```bash
# 演示：退出 1，因为路由回退且输出字段漂移
python3 -m tracediff diff demo-v1 demo-v2 --demo --threshold 20 \
  --min-delta-ms 2 --fail-on error,latency,output --format markdown

# CI：同一版本对下，为每个 case 选择最新的完整运行
python3 -m tracediff suite baseline candidate --dir .tracediff/checkout \
  --fail-on missing,error,output,warning --format markdown

# 演示：同一场景各取最近 20 条，区分单次波动与分位数回退
python3 -m tracediff trends v1 v2 --demo --case chat-normal --limit 20
```

`diff` 支持文件路径和运行 ID；`--ignore '/output/items/*/timestamp'` 可重复。`0` 成功，`1` 命中门禁，`2` 参数、数据或读取错误。`suite` 默认拦截用例缺失、报错、输出漂移和警告；`diff` 与 `trends` 默认报告但不拦截。详见[命令与数据手册](docs/guide.md)。

### 颜色与判断

| 状态 | 含义 |
|---|---|
| 绿色 · 一致 | 没有计入规则的变化。微小抖动、性能提升仍显示精确数值；`exact_match` 另行标记 |
| 黄色 · 变更 | 输入、输出、上游、名称变化，异常恢复或耗时回退 |
| 蓝色 · 新增 | 只有目标执行了这个节点 |
| 灰色虚线 · 移除 | 目标没有执行该节点，不表示源码被删除 |
| 红色 · 报错 | 目标节点抛错，优先于新增；被捕获的异常不一定表示整次请求失败 |

同时严格超过百分比阈值（默认 20%）与绝对阈值（默认 0 ms）才触发耗时回退。非零除以零不伪造百分比。总耗时来自真实运行计时，不是子节点求和。

### 本地优先，不等于自动匿名

**普通 SDK 默认采集 IO。** 对生产流量先使用 `TRACEDIFF_CAPTURE=metadata` 或 `trace_run(..., capture="metadata")`。常见敏感键会尝试遮蔽，但自由文本、标识符和异常栈可能仍含私人信息。忽略规则不是脱敏。不要提交 `.tracediff/`，分享前复核导出物。

本地服务只监听回环地址，不是多租户托管系统。采集会产生同步文件 IO；建议先用测试、预发或小比例抽样，按自己的负载测开销并设置保存周期。详见 [SECURITY.md](SECURITY.md)。

## 架构 / Architecture

```mermaid
flowchart LR
    A["Python · sync / async / ASGI"] --> B["trace_run + trace_node"]
    B --> C["Atomic local JSONL"]
    C --> D["Validate · align by node_id"]
    D --> E["DAG · I/O · latency"]
    E --> F["CLI · CI gates"]
    E --> G["Local HTTP API"]
    G --> H["React Flow · waterfall · drawer"]
    C --> I["Matched cases · P50 / P95"]
    I --> F
    I --> G
```

[本地验证与采集开销](docs/verification.md) · [架构细节](docs/architecture.md) · [单行 JSON Schema](docs/schema.json) · [开发与测试](CONTRIBUTING.md) · [许可证](LICENSE)

---

<a id="english"></a>
## English

**TraceDiff is a local regression workbench for Python services and AI agents.** Compare an execution before and after a change, see where the DAG diverged, and inspect payloads and latency side by side. It is a focused comparison tool, not a hosted observability stack.

![TraceDiff — compare local traces in English](docs/screenshots/overview-en.png)

### Quick start

From a checkout or extracted source archive, using Python 3.10+:

```bash
python3 -m tracediff demo
```

No package install, API key, database, Docker, Node.js or network access is needed. Open [127.0.0.1:8765](http://127.0.0.1:8765/) and use the language icon in the top bar for English. Add `--port 0` to select an available port and `--no-open` to suppress the browser. Stop with Ctrl+C.

If you have the portable build, run `python3 TraceDiff-0.1.0.pyz demo` instead. For the SDK, install the wheel or run `python3 -m pip install .` from the source root.

### What to try

1. **Gateway upgrade.** Wall time rises from 200 to 224 ms. A 12 ms gateway is new; routing goes from 20 to 32 ms. Select **Model inference**: two output fields differ with identical recorded inputs.
2. **429 fallback.** Switch the DEMO menu. A failed node, an added fallback and two skipped steps explain why a shorter trace is not necessarily better.
3. **Trends.** Compare recent runs of the same case across versions using sample counts, error counts, P50 and P95. These are descriptive signals, not significance tests.
4. **Import.** Open two local TraceDiff JSONL files for an in-memory comparison. Export a Markdown summary without payloads, or a full JSON report. The bundled demo is synthetic.

### Reproduce a real calculation regression

```bash
python3 -m examples.checkout --with-fix
python3 -m tracediff suite baseline candidate --dir .tracediff/checkout
# Expected exit 1: shipping erroneously charges 600 cents at exactly 100.00.
python3 -m tracediff suite baseline fixed --dir .tracediff/checkout
# Expected exit 0: all three cases pass.
```

The [checkout example](examples/checkout.py) executes the code rather than reading canned results. The shipping node sees identical inputs but emits a different fee. Its downstream total changes too. **Inspect first** highlights evidence, not guaranteed causation.

### Capture, compare, automate

```python
from tracediff import trace_node, trace_run

@trace_node("Score", node_id="score")
def score(x):
    return x * 2

with trace_run("v1", case_id="price"):
    score(10)
with trace_run("v2", case_id="price"):
    score(12)
```

Run `python3 -m tracediff serve` in the same directory. Use one run per request and one stable ID per logical node. Nested spans inherit a parent. Declare sequential edges with `parent_id` and additional join dependencies with `depends_on`. See [async fan-out](examples/async_agent.py) and [ASGI sampling](docs/guide.md#asgi).

```bash
python3 -m tracediff diff base.jsonl target.jsonl --threshold 20 \
  --min-delta-ms 2 --ignore '/output/created_at' --fail-on error,latency,output
python3 -m tracediff trends v1 v2 --case price --limit 20 --fail-on regression
```

Exit codes: **0** success, **1** policy failed, **2** invalid request or data. A regression requires exceeding both bounds, using unrounded values. Green means no scored change, amber means changed, blue means target-only, dashed gray means not observed in the target, and red means failed. The dashboard never sums overlapping spans.

**Privacy:** the regular SDK records payloads by default. Prefer `capture="metadata"` on sensitive traffic. Built-in key redaction is best effort. Review identifiers, free text, stack traces and exports. Use a private directory, sample requests, plan retention, and keep the dashboard on loopback.

[Reference](docs/guide.md) · [Architecture](docs/architecture.md) · [Schema](docs/schema.json) · [Contributing](CONTRIBUTING.md) · [Privacy](SECURITY.md)

MIT for original code. Bundled UI libraries and fonts retain their [own notices](tracediff/static/THIRD_PARTY_LICENSES.md), including the [Inter font license](tracediff/static/INTER-LICENSE.txt).
