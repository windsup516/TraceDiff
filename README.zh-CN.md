[English](README.md) · **简体中文** | [分步耗时实测](https://windsup516.github.io/TraceDiff/field/#view=time&lang=zh) · [离线看板](https://github.com/windsup516/TraceDiff/releases/latest/download/TraceDiff.html)

# TraceDiff｜对比代码修改前后各步骤的耗时

用同一份输入跑两个版本，**看每个函数、每个业务步骤快了还是慢了，相差多少毫秒**。沿调用图还能对比输入输出和调用次数，查看改过的 Python 代码行是否执行。

在仓库根目录用 Python 3.10+ 对比两份内置的[模拟网关运行记录](https://windsup516.github.io/TraceDiff/?demo=gateway&lang=zh)，无需安装依赖或调用模型。

```bash
python3 -m tracediff diff demo-v1 demo-v2 --demo --format impact
```

整次请求耗时增加了 **12%**（200 → 224 ms），但**路由这一步慢了 60%**。输出的 JSON 中，`findings` 里有这样一条记录：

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

去掉 `--format impact` 就能看到各步耗时表。多出的 24 ms 正好分成两部分：**新增的限流步骤用了 12 ms，路由多花了 12 ms（20 → 32 ms）**。模型和服务商都换了，推理仍耗时 170 ms。[分析自己的程序](#分析自己的程序)。

## 实测：检索程序升级前后，各步骤耗时对比

这是另一组实验，用 Python SDK 给本地 BM25 索引程序分步计时。处理同样的 1,014 份 FastAPI 公开文档，Python-Markdown 从 3.5.2 升至 3.9 后，64 条查询的排名不变，**索引更新与查询的总耗时中位数却增加了 116.3%**。

| P50（ms） | 升级前 | 升级后 | 增量 | 修复后 |
|---|---:|---:|---:|---:|
| **总耗时** | **167.450** | **362.201** | **+194.751** | **169.596** |
| **重新分词** | **0.349** | **170.571** | **+170.222** | **0.507** |
| 合并索引 | 97.956 | 118.213 | +20.257 | 95.301 |
| 缓存键计算 | 28.543 | 31.658 | +3.115 | 28.416 |
| 目录元数据 | 3.499 | 4.253 | +0.754 | 4.274 |
| 64 条查询 | 9.310 | 9.369 | +0.059 | 9.196 |

重新分词多花了 **170.222 ms**，但最早的输出变化出现在上游：目录元数据多了两个字段，导致 **9,957** 个章节的缓存失效。计算缓存键时排除这两个用不到的字段后，只需重建 **4** 个章节。

[对比修复后的 P50/P95](https://windsup516.github.io/TraceDiff/field/#view=time&mode=fixed&lang=zh) · [实验方法与原始数据](docs/index-regression.md) · [下载复现包](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0-field-kit.zip)

[![执行路径：从目录元数据的两个新增字段，追到缓存键变化、失效判定与重新分词](docs/screenshots/index-rebuild-zh.png)](https://windsup516.github.io/TraceDiff/field/#view=map&lang=zh)

表格取每版 60 次热缓存运行的中位数，含 SDK 开销，不含加载和渲染。总耗时单独测量，不能把各步的中位数相加。图中节点来自另一对单次运行。

## 分析自己的程序

在仓库根目录直接运行，或先用 `python3 -m pip install .` 安装，无需数据库或第三方运行时依赖。下表命令前加 **`python3 -m tracediff`** 或便携版的 [`python3 TraceDiff-0.4.0.pyz`](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0.pyz)。Windows 可用 `py -3` 替代 `python3`。

| 场景 | 命令与采集范围 |
|---|---|
| [Python 函数](docs/guide.md#profile) | `watch main.py` 保存后对比耗时和调用次数。单次执行用 `run main.py`；看行命中加 `--hits`（3.12+），逐行计时加 `--lines`。 |
| [任意命令](docs/guide.md#exec) | `exec -- ./app` 默认只比较**进程总耗时和退出状态**。在 `--` 前加 `--stdout json` 或 `--stdout text` 可对比输出。 |
| [跨语言步骤](docs/guide.md#exec) | `exec --steps --io -- ./app` 读取**程序主动上报**的步骤耗时、依赖和输入输出。 |
| [已有调用链](docs/guide.md#otel) | `otel before.json after.json --io` 对比两条完整的 OTLP/JSON 调用链及显式记录的输入输出。 |
| [后端与 Agent](docs/guide.md#sdk) | `serve --port 0` 查看 [Python SDK](examples/quickstart.py) 或 [ASGI 采样](docs/guide.md#asgi)生成的记录。跨版本保持 `node_id` 不变。 |
| [CI 与趋势](docs/guide.md#cli) | `suite v1 v2` 按版本配对测试用例。多次采样后用 `trends v1 v2 --case my-app` 对比 P50/P95。 |

把 `python3 -m tracediff exec -- ./app` 里的 `./app` 换成自己的命令，修改前后各跑一次，第二次会自动对比上一次。如果启动命令也变了，两次都要在 `--` 前指定相同的 `--case my-app`。

- **指定两次运行：** `diff` 接受运行 ID（`python3 -m tracediff list` 第一列）或 JSONL 路径。采集时用 `--label` 设置的版本名供 `suite`、`trends` 使用。
- **看板：** 执行 `python3 -m tracediff`，或把两份 JSONL 拖入离线看板。HTML 文件只读取记录，不执行程序。

<details>
<summary><strong>Python：修改一个函数，查看账单变化</strong></summary>

```bash
python3 -m tracediff watch --lines --source --io examples/energy.py
```

把 [energy.py](examples/energy.py) 中的 `cents_per_kwh = 50` 改成 `55` 并保存。先看 **usage_fee → 输出**，再看 **invoice → 输出**。三次调用分别多收 4、5、3 元，总额从 129.80 元变为 141.80 元。改回 `50` 后按 Ctrl+C 停止。暂停看板跟随不会暂停执行，请使用可重复运行的测试入口。

[内置的 Python 对比](https://windsup516.github.io/TraceDiff/?demo=compute&lang=zh)还改了两处：`peak_wh` 的耗时从 5.934 降到 2.045 ms，结果不变；`night_rebate` 两次都没执行。运行 `python3 -m tracediff diff energy-v1 energy-v2 --demo --format impact` 可见 3 处代码改动、2 个输出变化和 1 个未调用函数。

![Python 的修改行、命中情况、每次调用的输出和调用方耗时](docs/screenshots/charge-zh.png)

</details>

<details>
<summary><strong>Node.js → Go：找出多收的 6 元运费</strong></summary>

无需安装两种语言的工具链也能[查看已录制的对比](https://windsup516.github.io/TraceDiff/?demo=cart&lang=zh)。要自己运行，可使用下面的 [Node.js](examples/steps/checkout.mjs) 和 [Go](examples/steps/checkout.go) 示例。两者都已实现步骤上报。

```bash
go build -o bill examples/steps/checkout.go
python3 -m tracediff exec --case cart --label before --steps --io -- node examples/steps/checkout.mjs baseline
python3 -m tracediff exec --case cart --label after --steps --io -- ./bill candidate
python3 -m tracediff suite before after --fail-on missing,error,output,skipped
```

最后一条命令预期退出 **1**：恰好 100 元的订单，`shipping` 的 `/fee_cents` 从 0 变为 600，`invoice` 总额随之变为 106 元。[验证修复](docs/verification.md#execution-fidelity-and-command-adapters--跨运行时复测)或[只用 Node.js 复现](docs/guide.md#exec)。进程总耗时包含启动和等待时间，不能据此判断哪种语言更快。

</details>

<details>
<summary><strong>CI：先拦截错误版本，再验证修复</strong></summary>

```bash
python3 -m examples.checkout --with-fix
python3 -m tracediff suite baseline candidate --dir .tracediff/checkout
python3 -m tracediff suite baseline fixed --dir .tracediff/checkout
```

错误版本只有 `exact-limit` 失败（退出 **1**）。如果终端遇错即停，请单独执行最后一行：修复版 3 个用例全部通过（退出 **0**）。比较命令的参数或数据无效时退出 **2**。给开头的网关命令加上 `--fail-on latency`，即使总耗时增幅不到 20%，也能拦下变慢的路由节点。

</details>

<details>
<summary><strong>如何判断耗时变化、缺失记录和 CI 结果</strong></summary>

1. **先看能不能比。** 场景、采集模式或记录的环境不一致时，可能跳过相对耗时判定。可用 `--fail-on incomparable` 拦截。环境未验证不等于已匹配。
2. **看采样范围。** Python 的 `--io` 默认只保留每个函数的前 8 次调用。两版使用相同的 `--io-limit`（1–128），并查看 `sampled_io`。
3. **区分定义与调用。** 定义、类体、函数调用是不同的执行阶段。不可观测的行不能判作未命中。自动分析限于主线程和静态发现的项目内 Python 文件，不展开其他进程或 GPU 内部。
4. **确认记录是否完整。** 截断数据、未采集到的生成器产出都不能证明结果一致。`--fail-on error,output,uncovered,skipped` 也会拦截所选检查缺少证据的情况；部分采样未必触发 `skipped`。
5. **确认是否为同一步骤。** OTLP 优先匹配稳定 ID。无法区分的重试会标为待核对，不按位置强行配对。
6. **分清累计耗时和自身耗时。** 自身耗时扣除了已跟踪的子调用。逐行计时有额外开销；用多次运行和 `--threshold`、`--min-delta-ms` 双阈值过滤抖动。

[采集边界](docs/guide.md#profile) · [执行证据验收](docs/verification.md#execution-evidence) · [CI 判定规则](docs/guide.md#cli)

</details>

## 更多示例与文档

[下载发行版](https://github.com/windsup516/TraceDiff/releases/latest) · [429 降级](https://windsup516.github.io/TraceDiff/?demo=429&lang=zh) · [并行检索](examples/async_agent.py) · [快速体验包](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0-starter.zip)

**工具选择。** 找 Python 性能热点可用 [cProfile](https://docs.python.org/3/library/profile.html)，团队级 AI 可观测与评测可看 [Langfuse](https://github.com/langfuse/langfuse)、[Opik](https://github.com/comet-ml/opik) 或 [Phoenix](https://github.com/Arize-ai/phoenix)。要在本地验收一次改动，TraceDiff 可以把调用图、耗时瀑布、字段级输入输出差异和修改行放在一起看。

**隐私。** Python 自动分析默认不保存源码正文和输入输出。SDK 默认记录输入输出，敏感场景可用 `capture="metadata"`。分享前请检查记录，不要把 `.tracediff/` 提交到 Git。

[使用手册](docs/guide.md) · [架构](docs/architecture.md) · [数据格式](docs/schema.json) · [验收](docs/verification.md) · [CI](https://github.com/windsup516/TraceDiff/actions/workflows/ci.yml) · [参与贡献](CONTRIBUTING.md) · [安全](SECURITY.md) · [MIT](LICENSE) · [第三方声明](tracediff/static/THIRD_PARTY_LICENSES.md) · [Inter](tracediff/static/INTER-LICENSE.txt)
