<div align="center">
  <h1>TraceDiff｜修改前后程序的逐步耗时对比</h1>
  <p><strong>把同一条命令分别运行在 v1 和 v2，直接看到每个函数 / 业务步骤花了多久、慢了多少、结果哪里变了。</strong></p>
  <p>Git diff 告诉你改了哪些文件；TraceDiff 告诉你这些修改实际影响了哪一步。</p>
  <p><a href="https://windsup516.github.io/TraceDiff/field/#view=time&amp;lang=zh"><b>先看分步骤耗时对比</b></a>　·　<a href="https://windsup516.github.io/TraceDiff/?demo=gateway&amp;lang=zh">看网关拓扑对比</a>　·　<a href="https://github.com/windsup516/TraceDiff/releases/latest/download/TraceDiff.html"><b>下载离线看板</b></a>　·　<a href="https://github.com/windsup516/TraceDiff/releases/latest">Releases</a>　·　<a href="#english">English</a></p>
  <p><a href="https://github.com/windsup516/TraceDiff/actions/workflows/ci.yml"><img src="https://github.com/windsup516/TraceDiff/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>　Python 3.10+　·　No runtime dependencies　·　MIT</p>
</div>

## 你改完代码后，究竟是哪一步变慢了？

已经有一条运行命令？只需给修改前后各跑一次：

```bash
python3 -m tracediff exec --case my-app --label v1 -- ./app
# 修改程序后，仍然运行同一条命令
python3 -m tracediff exec --case my-app --label v2 -- ./app
python3 -m tracediff diff v1 v2 --format impact
```

需要内部函数或业务步骤时，加 `--steps` 读取程序上报的节点，或使用 Python `watch` / SDK / OTLP；TraceDiff 不会凭空猜测没有上报的内部耗时。

下面是同一个本地检索程序的真实三版本对比。输入、文档和查询保持一致；只改变了依赖与缓存键。表格不是总耗时猜测，而是 TraceDiff 对每个节点的独立记录：

| 业务步骤 | v1 基线 | v2 直接升级 | v2 相对 v1 | 修正缓存键后 |
|---|---:|---:|---:|---:|
| **总耗时** | **167.45 ms** | **362.20 ms** | **+194.75 ms / +116.3%** | **169.60 ms** |
| 目录元数据 | 3.50 ms | 4.25 ms | +0.75 ms / +21.5% | 4.27 ms |
| 缓存键计算 | 28.54 ms | 31.66 ms | +3.12 ms / +10.9% | 28.42 ms |
| **分词重建** | **0.35 ms** | **170.57 ms** | **+170.22 ms / +48,774.2%** | **0.51 ms** |
| 倒排索引合并 | 97.96 ms | 118.21 ms | +20.26 ms / +20.7% | 95.30 ms |
| 64 条查询 | 9.31 ms | 9.37 ms | +0.06 ms / +0.6% | 9.20 ms |

**一眼可见的结论：**不是 64 条查询变慢；是升级后的两个字段让 **9,957 个章节重新分词**，单步增加 **170.22 ms**。修正缓存键后只重建 4 节，总耗时回到 **169.60 ms**。这就是 TraceDiff 要回答的问题：**代码改动 → 哪个节点真的执行了 → 该节点耗时如何变化 → 输出和下游是否跟着变化。**

[打开这组逐节点耗时瀑布与拓扑对比](https://windsup516.github.io/TraceDiff/field/#view=time&lang=zh) · [查看缓存键修正后的版本](https://windsup516.github.io/TraceDiff/field/#view=time&mode=fixed&lang=zh) · [查看执行路径与字段差异](https://windsup516.github.io/TraceDiff/field/#view=map&lang=zh)

## TraceDiff 具体比较什么？

| 你关心的问题 | TraceDiff 给出的证据 |
|---|---|
| 修改后整体慢了多少？ | v1 / v2 总耗时、Δ ms、百分比，以及 P50 / P95 趋势 |
| **到底哪一步变慢？** | 每个函数或业务节点的耗时、调用次数、自身耗时与子调用耗时 |
| 结果是否被改坏？ | 字段级 JSON Pointer I/O Diff、文本差异、错误栈和下游传播 |
| 修改真的跑到了吗？ | 修改行命中、未执行分支、调用路径和拓扑新增 / 删除 |
| 这次比较能不能信？ | 采集环境、采样完整性和不可比记录单独标记，不把证据不足当成“没变化” |

**最短理解：**给 TraceDiff 两次同场景运行，它会把 `v1 → v2` 画成一张可点击的 DAG，并在节点上写出 `耗时 v1 → v2 (Δ%)`。点击节点即可看 Input / Output、调用关系、异常和源码命中；CLI / CI 可用退出码拦截回归。

## 不只适用于一个订单 Demo

- **已有任何命令：**在前面加 `tracediff exec --`，先比较进程耗时和退出状态；需要内部步骤时用 `--steps` 或导入 OTLP / JSON。
- **Python：**`python3 -m tracediff watch main.py` 自动记录函数耗时与修改行命中；`--io` 才保存输入输出正文。
- **后端 / Agent：**用 SDK 或 ASGI 采样标记业务节点，稳定 `node_id` 后即可比较路由、检索、模型、工具调用、缓存和降级分支。
- **其他语言：**Node.js、Go、Java、Rust、C++ 等可直接比较同一命令的总耗时 / 输出；每个内部步骤通过轻量 JSONL 协议或 OTLP 上报。

> **一句话：**TraceDiff 不是只告诉你“程序变慢了”，而是指出**哪一个节点从多少毫秒变成多少毫秒，以及这次修改是否真的被执行、是否改变了输出**。

[![TraceDiff 实测导览：从分词回退追到目录元数据的两个新字段](docs/screenshots/index-rebuild-zh.png)](https://windsup516.github.io/TraceDiff/field/)

> 这是用 TraceDiff v0.4.0 做的独立实验，非上游事故。每组 60 次热缓存运行，含 SDK，不含加载和渲染；不同节点的 P50 不能简单相加。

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

### TraceDiff — compare the time spent by every step before and after a code change

Run the same command as **v1** and **v2**. TraceDiff compares the total runtime, each function or business step, call paths, inputs/outputs, and whether the changed code was actually executed. No account, database, Docker, model key, or runtime package dependency is required.

### A real three-version comparison

If you already have a command, run that same command twice:

```bash
python3 -m tracediff exec --case my-app --label v1 -- ./app
# edit the program, then run the same command again
python3 -m tracediff exec --case my-app --label v2 -- ./app
python3 -m tracediff diff v1 v2 --format impact
```

Add `--steps` for named internal steps, or use Python `watch`, the SDK, or OTLP. TraceDiff never invents timings for internals that were not reported.

The table below comes from the same local BM25 index over 1,014 public documents. The input, documents, and queries stayed fixed; only the dependency and cache key changed.

| Step | v1 baseline | v2 after upgrade | Δ v2 − v1 | after cache-key fix |
|---|---:|---:|---:|---:|
| **Total** | **167.45 ms** | **362.20 ms** | **+194.75 ms / +116.3%** | **169.60 ms** |
| Metadata | 3.50 ms | 4.25 ms | +0.75 ms / +21.5% | 4.27 ms |
| Cache-key calculation | 28.54 ms | 31.66 ms | +3.12 ms / +10.9% | 28.42 ms |
| **Token rebuild** | **0.35 ms** | **170.57 ms** | **+170.22 ms / +48,774.2%** | **0.51 ms** |
| Inverted-index merge | 97.96 ms | 118.21 ms | +20.26 ms / +20.7% | 95.30 ms |
| 64 queries | 9.31 ms | 9.37 ms | +0.06 ms / +0.6% | 9.20 ms |

The answer is not “the queries got slower”: two new fields caused **9,957 chapters to be tokenized again**, adding **170.22 ms** in one step. After fixing the cache key, only four chapters were rebuilt and the total returned to **169.60 ms**. That is the core loop: **code change → executed node → per-node timing delta → output and downstream impact**.

[Open the per-step timing waterfall](https://windsup516.github.io/TraceDiff/field/#view=time&lang=en) · [Open the fixed-cache comparison](https://windsup516.github.io/TraceDiff/field/#view=time&mode=fixed&lang=en) · [Inspect execution paths and field diffs](https://windsup516.github.io/TraceDiff/field/#view=map&lang=en)

### What TraceDiff compares

- **How much slower?** Total v1/v2 time, exact Δ ms, percentage change, and P50/P95 trends.
- **Which step changed?** Per-function or per-node latency, call count, self time, and child-call time.
- **Did the result change?** Field-level JSON Pointer I/O diffs, text diffs, errors, and downstream propagation.
- **Did the modified code run?** Hit lines, uncovered branches, call paths, and topology additions/removals.
- **Can the comparison be trusted?** Capture environment, sample completeness, and incomparable records are explicit instead of being treated as “no change”.

TraceDiff renders `v1 → v2` as a clickable DAG whose nodes show `time v1 → v2 (Δ%)`; click a node for input/output, call relationships, errors, and source hits. CLI/CI exit codes can gate regressions.

[![TraceDiff field guide: tracing a rebuild regression back to two new metadata fields](docs/screenshots/index-rebuild-zh.png)](https://windsup516.github.io/TraceDiff/field/#view=map&lang=en)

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
