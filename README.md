<div align="center">
  <img src="frontend/public/mark.svg" width="56" alt="TraceDiff">
  <h1>TraceDiff</h1>
  <p><strong>Git diff for program execution.</strong><br>
  Git 告诉你改了什么，TraceDiff 告诉你哪些改动跑到了、结果哪里变了、时间花在哪一步。</p>
  <p><a href="https://windsup516.github.io/TraceDiff/field/"><b>交互实测</b></a>　·　<a href="https://windsup516.github.io/TraceDiff/field/#view=map&amp;lang=en">Interactive case study</a>　·　<a href="https://windsup516.github.io/TraceDiff/?demo=cart&amp;lang=zh">原版看板</a>　·　<a href="https://github.com/windsup516/TraceDiff/releases/latest/download/TraceDiff.html"><b>下载离线看板</b></a>　·　<a href="https://github.com/windsup516/TraceDiff/releases/latest">Releases</a>　·　<a href="#english">English</a></p>
  <p><a href="https://github.com/windsup516/TraceDiff/actions/workflows/ci.yml"><img src="https://github.com/windsup516/TraceDiff/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>　Python 3.10+　·　No runtime dependencies　·　MIT</p>
</div>

**64 条查询排名都没变，为什么耗时翻了一倍？** 对同一批 1,014 份公开文档，升级依赖后本地索引更新和查询的 P50 从 **167.45 ms** 增至 **362.20 ms**。分词耗时增加最多，最早变化的却是上游的目录元数据。

[![TraceDiff 实测导览：从分词回退追到目录元数据的两个新字段](docs/screenshots/index-rebuild-zh.png)](https://windsup516.github.io/TraceDiff/field/)

**[点开执行路径](https://windsup516.github.io/TraceDiff/field/)** → 在「目录元数据」看 I/O，再切换缓存键。两个新增字段让 9,957 节全部重建。修正后只重建 4 节，P50 回到 **169.60 ms**。如果只按 ID 复用呢？[换一批文档](https://windsup516.github.io/TraceDiff/field/#view=gate&lang=zh&corpus=update&policy=id-only)，会漏掉 391 条过期记录。

[源码命中](https://windsup516.github.io/TraceDiff/field/#view=code&lang=zh) · [60 轮耗时](https://windsup516.github.io/TraceDiff/field/#view=time&lang=zh) · [排查笔记与验证脚本](docs/index-regression.md) · [下载离线实验包](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0-field-kit.zip)

> 这是用 TraceDiff v0.4.0 做的独立实验，非上游事故。实测导览提供额外的交互讲解，原版工具和导览源码都在包里。每组 60 次热缓存运行，含 SDK，不含加载和渲染。

**TraceDiff 在本地对比两次运行的结果、耗时和执行路径。** 无需账号、数据库、Docker 或模型密钥。先直接跑原有命令，需要看内部步骤时再加采集。

### 已经有一条运行命令？在前面加 `tracediff exec --`

**[v0.4.0 跨语言订单演示](https://windsup516.github.io/TraceDiff/?demo=cart&lang=zh) · [下载快速体验包](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0-starter.zip)**。解压后双击 `TraceDiff.html` 看效果，不需要安装环境。用自己的程序时，复制包里的 `TraceDiff-0.4.0.pyz`，运行 `python3 TraceDiff-0.4.0.pyz exec -- node app.js`。

已有源码？在仓库根目录运行下面的 Node.js 示例，不需要安装 TraceDiff：

```bash
python3 -m tracediff exec -- node examples/steps/checkout.mjs
```

把 `node examples/steps/checkout.mjs` 换成你平常的命令，如 `java Main`、`./solver` 或 `cargo run --release`。修改程序后再跑一次，终端自动对比同一命令的上次记录。执行 `python3 -m tracediff` 打开本地看板。

| 想看到什么 | 怎么接入 |
|---|---|
| 进程总耗时、退出状态 | `exec -- 程序 参数`，不用改代码，默认不保存输入输出正文 |
| 文本或 JSON 结果哪里变了 | `exec --stdout text -- 程序` 或 `exec --stdout json -- 程序`，仅用于可保存的输出 |
| 任意语言每个步骤的耗时、依赖和 I/O | [`exec --steps --io`](docs/guide.md#exec) 读取程序上报的步骤，已有 OpenTelemetry 的服务直接用 [`otel`](docs/guide.md#otel) |
| Python 哪个函数或改动行跑到了 | `run --lines main.py` 或 `watch --hits main.py`（`--hits` 需 Python 3.12+） |

**进程计时包含启动、等待和命令内的构建时间，不会凭空推断内部调用。** 同一个场景换了命令或语言？两次指定相同的 `--case`。

**不装 Node.js 和 Go 也能看跨语言案例**：在本版离线看板的 DEMO 菜单中选「跨语言订单」，或直接运行 `python3 -m tracediff diff cart-node cart-go --demo`。下面是用 [Node.js](examples/steps/checkout.mjs) 和 [Go](examples/steps/checkout.go) 重新计算同一笔 100 元订单的命令：

```bash
python3 -m tracediff exec --case cart --label before --steps --io -- node examples/steps/checkout.mjs baseline
go build -o bill examples/steps/checkout.go
python3 -m tracediff exec --case cart --label after --steps --io -- ./bill candidate
python3 -m tracediff suite before after --fail-on missing,error,output,skipped
```

预期最后一条命令退出 **1**：`shipping` 的 `/fee_cents` 从 0 变为 600，`invoice` 总额随之从 100 元变为 106 元。不装 Go 也能试：跳过构建，把 `./bill candidate` 换成 `node examples/steps/checkout.mjs candidate`。打开看板，点节点看字段，点「耗时瀑布」看每步耗时。

**验收自己或 AI 写的代码。** Python 3.12+ 可以用 `--hits` 检查修改行是否执行，保留函数耗时，不逐行计时。采集不完整时，报告区分「已确认变化」和「证据不足」，CI 也可以拦下缺少证据的检查。

## 从哪里开始？

| 我想…… | 最短路径 |
|---|---|
| 先看效果 | 点开 [跨语言订单](https://windsup516.github.io/TraceDiff/?demo=cart&lang=zh) · [电费计算](https://windsup516.github.io/TraceDiff/?demo=compute&lang=zh) · [网关升级](https://windsup516.github.io/TraceDiff/?demo=gateway&lang=zh) · [429 降级](https://windsup516.github.io/TraceDiff/?demo=429&lang=zh) |
| 离线看报告 | 下载 [TraceDiff.html](https://github.com/windsup516/TraceDiff/releases/latest/download/TraceDiff.html)，双击即可。可拖入两份 TraceDiff JSONL，在浏览器内对比 |
| 自动分析 Python 脚本 | 把 [TraceDiff-0.4.0.pyz](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0.pyz) 放到项目目录，用项目自己的 Python 运行下面的命令 |

```bash
python3 TraceDiff-0.4.0.pyz watch main.py
```

把 `main.py` 换成你的计算入口。首次运行自动打开本地看板。保存入口或它导入的本地 Python 文件，TraceDiff 就用新进程重跑，对比最近两次记录。可以暂停跟随、任选历史版本。按 **Ctrl+C** 停止。

**请使用可重复执行的测试入口。** 保存会真实执行脚本，包括写文件、发请求等操作。「暂停跟随」只暂停画面更新，不会停止执行。默认保留函数名、行号、代码指纹和计时，不保存源码正文或参数。需要看代码和结果时，在脚本名前加 `--source --io`。

### 从源码试一次

在克隆或解压后的仓库根目录执行，**不需要先安装**。Windows 可将 `python3` 换成 `py -3`。

```bash
python3 -m tracediff watch --lines --source --io examples/energy.py
```

把 [energy.py](examples/energy.py) 的 `cents_per_kwh = 50` 改为 `55` 并保存。点 **usage_fee → 输出** 看三次调用；再点 **代码与耗时 → 直接调用方 → 输出** 看账单。改回 `50` 即可观察恢复。只看内置示例可运行 `python3 -m tracediff demo --port 0`，macOS 也可双击 [TraceDiff.command](TraceDiff.command)。

### 用一次对比验收代码改动

```bash
python3 -m tracediff diff energy-v1 energy-v2 --demo --format impact
```

不启动服务器，直接得到适合 Coding Agent 或 CI 读取的精简 JSON：**3 个代码改动、2 个输出变化、1 个未执行的函数**。调价发生在 `energy.py:14`，账单结果也跟着变化；夜间优惠 `energy.py:23` 根本没跑到。加 `--fail-on error,output,uncovered` 时本例按预期退出 1。报告不含参数、结果正文或源码，仍含节点 ID、版本与相对位置。

- **先看能不能比。** 场景、采集模式、I/O 采样上限或记录的环境不一致时，保留实测时间，跳过相对耗时判定。需要拦截不可比的记录，加 `--fail-on incomparable`。
- **再看采到了多少。** 自动分析默认不存 I/O；加 `--io` 后每个函数只留前 8 次。第 9 次才出错？两版都用 `--io --io-limit 12`（可选 1–128），或单独复现该输入。查看 `sampled_io`，未采集的调用不能算验证通过。
- **区分定义和调用。** 移动函数定义可能改变默认值；看板按实际执行的外层、类体和函数体分别标记。解释器无法独立观察的行显示为未知，而非未命中。
- **只判定有证据的变化。** 说明文字被截断不算输出漂移，完整的运费从 0 变为 600 仍会被发现。未采到生成器产出时，模块的隐式返回值不算验收通过。
- **让检查缺项也能阻断 CI。** `--fail-on error,output,uncovered,skipped` 同时检查报错、输出变化、未命中修改及所选检查缺少证据的情况。部分采样不一定触发 `skipped`，详见[门禁说明](docs/guide.md#cli)。
- **不要把调用顺序当成业务身份。** OTLP 优先使用稳定 ID；同名调用可按唯一输入或已对齐的上游匹配。无法区分的重试标为「待核对」，不会当作一致或输出漂移。详见[对齐规则](docs/guide.md#otel)。

## 同一张账单，三种不同的修改

内置电费案例由[两次实际 Python 执行](scripts/compute_example.py)生成，使用示例读数，不是客户数据。三块电表分别用了 80、100、60 度电。

| 改动 | 看板证据 | 如何决策 |
|---|---|---|
| `usage_fee` · 电价从 0.50 调到 0.55 元 | 同样输入调用 3 次，金额分别增加 4、5、3 元；`invoice` 的 `price_cents` 从 12980 变为 14180 | 核对这 12 元是不是预期调价 |
| `peak_wh` · 重复求和改为前缀和 | 峰值仍是 5490 Wh；这次记录从 5.934 降到 2.045 ms | 用更多输入和重复运行验证优化 |
| `night_rebate` · 夜间优惠也改了 | 两次都未启用夜间方案，没有耗时可比 | 增加 `night_plan=True` 的测试，别把没跑当作没问题 |

![用电费用：修改行、命中次数、每次调用、函数耗时和调用方](docs/screenshots/charge-zh.png)

**看耗时要分清口径。** 累计耗时包含子函数，自身耗时扣除已跟踪的子函数；总耗时单独计时，不能把父子节点相加。逐行跟踪有开销，单次结果不等于性能保证。可用最小毫秒差过滤抖动，用趋势页比较同场景多次运行的 P50 / P95。

<details>
<summary>更多截图：热点代码、多模型网关、字段差异、429 降级</summary>

![峰值计算的行级耗时](docs/screenshots/peak-zh.png)
![网关：总耗时只增 12%，路由却增了 60%](docs/screenshots/overview-zh.png)
![模型输出中两处字段变化](docs/screenshots/io-zh.png)
![429 降级与跳过的节点](docs/screenshots/fallback-en.png)
![异常栈](docs/screenshots/error-en.png)

网关为确定性模拟场景，不访问模型。绿色表示规则内一致，黄色表示变更，蓝色为新增，灰色虚线表示目标未观察到，红色为执行报错。单次未执行不等同于删除源码。默认同时严格超过 20% 和 0 ms 才报耗时回退。

</details>

## 和现有工具怎么选？

| 工具 | 更适合 | 选择 TraceDiff 的理由 |
|---|---|---|
| [cProfile / pstats](https://docs.python.org/3/library/profile.html) | 分析 Python 函数调用次数与热点 | 希望把两版的代码修改、逐行计时、调用图和返回值放在一起看 |
| [Langfuse](https://github.com/langfuse/langfuse) | 团队管理提示词、追踪 LLM 应用、评估实验 | 只想在本地判断一次普通程序修改的影响，不想为此部署服务 |
| [Opik](https://github.com/comet-ml/opik) | Agent 追踪、数据集实验、自动评价与线上监控 | 要先在一个可重复的入口上快速定位具体函数与变化字段 |
| [Phoenix](https://github.com/Arize-ai/phoenix) | 基于 OpenTelemetry 的 AI 追踪、数据集与评估 | 已有两份 OTLP/JSON 导出，想离线对比步骤与拓扑，不需要常驻后端 |

这些平台也有实验和比较能力。TraceDiff 的取舍是**让一次本地改动的反馈更直接**，而不是替代生产监控、团队协作、分布式采集或模型质量评估。

## 更深入地看程序内部

1. **普通 Python 程序**：`watch` 保存后重跑，`run` 仅运行一次。自动分析限于主线程及静态发现的项目内 Python 文件。C/C++ 扩展、GPU 内核、其他线程或进程内部不会自动展开。
2. **其他语言的系统**：能改测试入口时，用 [步骤协议](docs/guide.md#exec) 输出每步一行 JSON。已有 [OTLP/JSON](docs/guide.md#otel) 时用 `otel`，每个文件一条完整 trace。两者都不自动读取其他语言的源码。
3. **后端和 Agent**：在目标环境安装 [wheel](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/tracediff-0.4.0-py3-none-any.whl) 或从仓库运行 `python3 -m pip install .`，用 [Python SDK](docs/guide.md#sdk) 标记业务节点，或使用 [ASGI 采样](docs/guide.md#asgi)。

```bash
# 通用示例：配送路径计算新增路况检查，路线步骤 20 → 32 ms，距离增加 220 米
python3 -m tracediff otel examples/otel/before.json examples/otel/after.json --io
```

<details>
<summary>SDK 示例：不跟踪整个项目，只关注业务步骤</summary>

```python
from tracediff import trace_node, trace_run

@trace_node("电费", node_id="fee")
def fee(kwh, rate):
    return kwh * rate

for version, rate in [("v1", 50), ("v2", 55)]:
    with trace_run(version, case_id="bill", strict=True):
        amount = fee(240, rate)
        with trace_node("账单", node_id="invoice", parent_id="fee") as span:
            span.set_input(amount)
            span.set_output({"price_cents": amount + 980})
```

在同一工作目录启动 `python3 -m tracediff serve --port 0`。跨版本保持 `node_id` 稳定，在单次运行内唯一。嵌套会自动关联父级，多分支汇合用 `depends_on`，见[异步示例](examples/async_agent.py)。

</details>

### 发布前拦截回归

[订单示例](examples/checkout.py)把包邮条件 `>=` 误写为 `>`，只有恰好 100 元的订单多收 6 元。对比修正前后，分别得到退出码 1 和 0：

```bash
python3 -m examples.checkout --with-fix
python3 -m tracediff suite baseline candidate --dir .tracediff/checkout
# exact-limit   fail   output   shipping
python3 -m tracediff suite baseline fixed --dir .tracediff/checkout
# 3 cases · 0 failed
```

`diff` 比较两个运行 ID 或文件，`suite` 比较多用例，`trends` 比较多次采样。可拦截报错、慢节点、输出变化、修改行未命中等。[CLI、策略和 HTTP API](docs/guide.md#cli)

**数据留在本地，不代表可以随意分享。** 默认目录 `.tracediff/traces`。普通 SDK 默认记录 IO，敏感场景优先用 `capture="metadata"`；自动分析则默认不采集 IO 正文。JSON 可能含源码、参数和异常，Markdown 仍含文件名和标识符。请勿提交记录目录。[隐私与边界](SECURITY.md)

## 架构 / Architecture

```mermaid
flowchart LR
    A["Python run / watch"] --> B["Source index + function profile"]
    B --> D["Local JSONL"]
    X["Any local command · exec"] --> Y["Process · optional stdout or named steps"]
    Y --> D
    C["SDK / ASGI"] --> D
    D --> F["Validate and align by stable ID"]
    E["OTLP/JSON pair"] --> F
    F --> G["Code · topology · I/O · timing"]
    G --> H["CLI / CI"]
    G --> I["Loopback API"]
    I --> J["React Flow dashboard"]
    D --> K["Offline HTML · in-browser diff"]
    K --> J
```

[设计与判定规则](docs/architecture.md) · [验收及开销](docs/verification.md) · [使用手册](docs/guide.md) · [贡献指南](CONTRIBUTING.md) · [MIT](LICENSE)

---

<a id="english"></a>
## English

**Git diff for program execution.** Follow a calculation from changed lines to call counts, per-step costs, and differences in the final result. No account, database, Docker, model key or runtime package dependency.

**[64 rankings matched. Why did the runtime double?](https://windsup516.github.io/TraceDiff/field/#view=map&lang=en)** A change in heading metadata invalidated 9,957 cache entries in a local BM25 index. Reindexing was the largest slowdown, but an upstream node was the first to produce different output for the same recorded input. Fixing the key brought median update and retrieval time from 362.20 ms back to 169.60 ms (baseline: 167.45 ms). An ID-only shortcut [left 391 stale rows](https://windsup516.github.io/TraceDiff/field/#view=gate&lang=en&corpus=update&policy=id-only) on a newer snapshot.

[Source-line probe](https://windsup516.github.io/TraceDiff/field/#view=code&lang=en) · [Method and limitations](docs/index-regression.md#english) · [Reproduce offline](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0-field-kit.zip). This guided case study adds a walkthrough to v0.4.0, not a new release. Each strategy had 60 warm trials including SDK recording but excluding document loading and rendering.

### Start with the command you already use

**[Try the v0.4.0 cross-language demo](https://windsup516.github.io/TraceDiff/?demo=cart&lang=en) · [Download the starter kit](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0-starter.zip)**. Open `TraceDiff.html` without installing anything. For your own program, copy the portable CLI to your project and run `python3 TraceDiff-0.4.0.pyz exec -- node app.js`.

From a source checkout, try the Node.js example without installing TraceDiff:

```bash
python3 -m tracediff exec -- node examples/steps/checkout.mjs
# Edit the program and run that same command again. Then open the local dashboard:
python3 -m tracediff
```

Replace the command after `--` with `java Main`, `./solver` or your normal entry point. The default records elapsed time and exit status, not payloads. Opt in to `--stdout json` or `--stdout text` to compare results. Use the same `--case` across different commands. Process time includes startup and any compilation; it cannot explain individual functions.

For individual steps, compare the same order across two implementations with [the small JSONL contract](docs/guide.md#exec). No language-specific tracing package is required. Open **DEMO → Cross-language checkout** or run `python3 -m tracediff diff cart-node cart-go --demo` to inspect the recorded pair without Node.js or Go. To record it yourself:

```bash
python3 -m tracediff exec --case cart --label before --steps --io -- node examples/steps/checkout.mjs baseline
go build -o bill examples/steps/checkout.go
python3 -m tracediff exec --case cart --label after --steps --io -- ./bill candidate
python3 -m tracediff suite before after --fail-on missing,error,output,skipped
```

Expect exit **1**: `shipping` adds 600 cents to an order at the exact threshold; `invoice` changes downstream. No Go? Skip the build and use `node examples/steps/checkout.mjs candidate` instead of `./bill candidate`. Use Python `run` / `watch` for automatic source-level profiles, or `otel` for existing service traces.

[Try the live demo](https://windsup516.github.io/TraceDiff/?demo=compute&lang=en) · [Download the offline HTML](https://github.com/windsup516/TraceDiff/releases/latest/download/TraceDiff.html) · [Portable CLI](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0.pyz)

[![Electrical billing: three source edits, five executed steps](docs/screenshots/compute-en.png)](https://windsup516.github.io/TraceDiff/?demo=compute&lang=en)

**Python and CI:** `python3 -m tracediff watch --hits main.py` records line presence without line costs on Python 3.12+. `python3 -m tracediff diff energy-v1 energy-v2 --demo --format impact` returns a compact, payload-free change summary for a coding agent. Different cases, capture settings or runtimes suppress relative timing checks; unresolved OTLP retries are not scored as output drifts.

With `run` or `watch`, opt in to sampled arguments and results via `--io` (first 8 calls per function). To investigate a later call, rerun **both** versions with e.g. `--io --io-limit 12` (1–128). Inspect `sampled_io` and `gate.skipped`; an unrecorded call is not a passing test. See [policy codes](docs/guide.md#cli) for strict gates.

Declaration order, class bodies and calls have distinct execution evidence. With `--fail-on output,skipped`, an omitted generator result or a truncated field cannot silently pass. A complete sibling field can still prove a real change. [Reproduce these cases](docs/verification.md#execution-evidence).

### Watch an ordinary script

Put the portable file next to a trusted, repeatable entry point. Use the project's own Python 3.10+ interpreter:

```bash
python3 TraceDiff-0.4.0.pyz watch main.py
```

The first run opens a local dashboard. Saving the entry point or a discovered local import starts a fresh process and compares the latest two records. Pausing the view does **not** pause execution. Stop with Ctrl+C. Use `run` for a single execution. Source text and I/O are opt-in.

From a clone or extracted source archive, try the built-in example without installing anything:

```bash
python3 -m tracediff watch --lines --source --io examples/energy.py
```

Change `cents_per_kwh = 50` to `55` and save. Open **usage_fee → Output**, then **Code & timing → Direct callers → Invoice → Output**. Three calls account for an increase of 1,200 cents. The bundled comparison also changes the peak calculation without changing its result and edits a night discount that neither run exercised. Timings are examples from one machine, not speedup guarantees.

![Changed lines, hits, self time and caller impact](docs/screenshots/charge-en.png)

<details>
<summary>See the peak calculation and the API gateway</summary>

![Peak demand implementation](docs/screenshots/peak-en.png)
![Gateway upgrade](docs/screenshots/overview-en.png)

</details>

### Which workflow fits?

- **Python development:** no source edits required for profiling. Track the main thread and statically discovered local Python files. Native code, GPU kernels, workers and subprocesses are not individually profiled. Inclusive time includes children; self time excludes observed children. Do not add overlapping times. Use repeated samples and the P50/P95 view to investigate noise.
- **Services in other languages:** `python3 -m tracediff otel examples/otel/before.json examples/otel/after.json --io` compares two complete exported traces. It does not infer source-level changes from spans. See [OTLP mapping](docs/guide.md#otel).
- **Backends and AI agents:** use the [SDK](docs/guide.md#sdk) for stable domain nodes or [sample ASGI requests](docs/guide.md#asgi). The [gateway](https://windsup516.github.io/TraceDiff/?demo=gateway&lang=en) and [429 fallback](https://windsup516.github.io/TraceDiff/?demo=429&lang=en) are synthetic. Run `python3 -m tracediff demo --port 0` locally.
- **Offline review:** double-click `TraceDiff.html` and open two complete TraceDiff JSONL files. It contains the demo, fonts, dashboard and browser comparator. No API or CDN is needed. Only the Python tools run scripts.
- **CI:** compare two runs, a set of matched cases, or repeated version cohorts. Exit codes: 0 success, 1 failed policy, 2 invalid data or arguments for comparison commands.

```bash
python3 -m examples.checkout --with-fix
python3 -m tracediff suite baseline candidate --dir .tracediff/checkout  # 1: shipping +600 cents
python3 -m tracediff suite baseline fixed --dir .tracediff/checkout      # 0: all three pass
python3 -m tracediff diff energy-v1 energy-v2 --demo --format markdown
```

**Compared with other tools:** [cProfile](https://docs.python.org/3/library/profile.html) is a good first choice for CPU hotspots. [Langfuse](https://github.com/langfuse/langfuse), [Opik](https://github.com/comet-ml/opik) and [Phoenix](https://github.com/Arize-ai/phoenix) support broader AI tracing, evaluation or experiment workflows. Choose TraceDiff for a focused local feedback loop across source edits, timings and outputs. It is not a production telemetry backend.

**Privacy:** automatic profiling defaults to metadata. The regular SDK defaults to full capture; prefer `capture="metadata"` for sensitive traffic. Inspect reports before sharing, especially JSON exports. Keep the server on loopback and set a retention policy.

[Reference](docs/guide.md) · [Architecture](docs/architecture.md) · [Schema](docs/schema.json) · [Verification](docs/verification.md) · [Contributing](CONTRIBUTING.md) · [Privacy](SECURITY.md)

MIT for original code. Bundled libraries and fonts retain their [notices](tracediff/static/THIRD_PARTY_LICENSES.md) and [Inter license](tracediff/static/INTER-LICENSE.txt).
