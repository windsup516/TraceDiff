# 64 条检索排名都没变，谁让 9,957 个章节重新分词了？

[交互报告](https://windsup516.github.io/TraceDiff/field/) · [单篇源码探针](https://windsup516.github.io/TraceDiff/field/#view=code&lang=zh) · [错误修复反例](https://windsup516.github.io/TraceDiff/field/#view=gate&lang=zh&corpus=update&policy=id-only) · [实验包，6.7 MiB](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0-field-kit.zip) · [English](#english)

下面是同一条检索流水线，三次执行中两个节点的输出。哪一列有问题？

| 节点 | A | B | C |
|---|---:|---:|---:|
| 合并后，索引包含的词项总次数 | 787,336 | 787,336 | 787,336 |
| 本次重建处理的词项次数 | 0 | 787,336 | 387 |
| 64 个查询里排序和基线不同的个数 | 0 | 0 | 0 |

A 是热缓存基线。B 是一次依赖升级。C 是修正缓存键后的结果。**只看检索接口的返回值，三列没有区别。** 可中间那一列把全部章节又分了一遍词。最后一列只需要改 4 个标题，恰好涉及 387 次词项出现。这里把标题词计两遍，是这个索引的加权策略，不是文档的原始字数。

这是一项可离线重跑的本地实验。用 [FastAPI 0.115.12 的公开文档](https://github.com/fastapi/fastapi/tree/0.115.12/docs) 作为第一批输入，提取 25 个目录的 1,014 份 Markdown，搭了一个用 Python 实现的增量 BM25 索引。FastAPI 并不使用这里的缓存策略。本文既不是上游故障通报，也没有测量 Markdown 解析库本身的速度。

[![TraceDiff 导览：目录元数据、指纹、失效计划和分词之间的依赖](screenshots/index-rebuild-zh.png)](https://windsup516.github.io/TraceDiff/field/)

## 先分清两件事：页面变了，还是解析器返回的别的东西变了？

旧缓存来自 Python-Markdown 3.5.2。对同一批文档用 3.9 重新渲染，逐页比较，HTML 字节完全相同。可索引器消费两个输出：一份是 HTML，另一份是目录扩展生成的标题对象。给网页做快照测试只覆盖到前者。

用一行 Markdown 就可以隔离这个现象。解压实验包后，在包含 `replay/` 的目录执行下列代码。只用 Python 3.10+，两版依赖的原始 wheel 已经放在包里。不必把不同版本轮流安装进当前环境。

```python
from pathlib import Path
from subprocess import check_output
import json
import sys

wheels = sorted(Path("replay/fixtures").glob("*.whl"))
assert len(wheels) == 2
probe = """
import json, sys
sys.path.insert(0, sys.argv[1])
import markdown
md = markdown.Markdown(extensions=["toc"])
html = md.convert("# Middleware")
print(json.dumps([markdown.__version__, html, md.toc_tokens[0]]))
"""
def render(wheel):
    return json.loads(check_output([sys.executable, "-I", "-B", "-c", probe, str(wheel)]))

(v1, html1, old), (v2, html2, new) = map(render, wheels)
print(v1, v2, html1 == html2, old == new)
print({k: new[k] for k in sorted(new.keys() - old.keys())})
assert html1 == html2
assert old != new
assert all(old[k] == new[k] for k in ("id", "level", "name"))
```

输出：

```text
3.5.2 3.9 True False
{'data-toc-label': '', 'html': 'Middleware'}
```

这里刻意用了两个解释器进程。只在同一个进程里调换 `sys.path` 顺序，很可能第二次仍从 `sys.modules` 取回刚才导入的库。上面同时打印版本和两个比较结果，就是为了能识别这类实验错误。

两边的目录树都有 `children`。索引器先将子节点展开成独立条目，不把整棵子树塞进父标题的缓存键。对最简单的这个标题，剩下的 `id`、`level` 和 `name` 三项相同，但 3.9 的对象还带两个属性。**一个空字符串也足以导致缓存失效**：缺少键和存在值为空的键，序列化结果不同。即使对 JSON 的键排序，也只能消除顺序差异，并不能消除字段集合差异。

## 从热点倒着查，先看分词器收到多少活

这次把索引更新拆成清单、正文、目录、章节分割、缓存快照、指纹、失效计划、分词、倒排表合并和查询十个阶段。用 TraceDiff Python SDK 给它们指定跨版本稳定的 `node_id`，再记录阶段之间真实的数据依赖。例如，做失效判定同时需要当前指纹和旧缓存；只记一个调用栈上的父函数会漏掉一侧的依赖。具体实现见包里的 `replay/pipeline.py`。

把升级前后的两份业务记录交给 v0.4.0 原版 CLI：

```bash
python3 replay/runtime/TraceDiff-0.4.0.pyz diff replay/records/pipeline/same-baseline.jsonl replay/records/pipeline/same-upgrade.jsonl --min-delta-ms 5
```

这次独立采集的总耗时为 167.318 → 390.316 ms。10 个节点里有 5 个发生变化。最大的耗时增量出现在 `tokenize`：从 0.335 到 181.751 ms。更有用的线索只有一行：

```text
Same recorded input, different output: toc
```

为什么不先优化正则表达式？因为旧版本分词器的输入计划是重建 0 节，新版本却是 9,957 节。这不是两个等量任务。再看上游，只有 `toc` 同时满足「记录的输入相同」和「记录的输出不同」。沿着 `toc → fingerprint → plan → tokenize` 核对每个边界，可以逐个回答：哪些对象增加字段？多少键变了？计划重建多少条？最后实际写了几条？

这里的「输入相同」有明确范围。目录节点记录文档数量、目录数和按固定顺序得到的源文档清单指纹。输出包括各字段的出现次数、标题名摘要和一个可读样本。依赖版本本身不是清单的一部分。因此诊断只提供调查起点，**不能据此宣称找到了唯一原因**。要验证因果，下一步还得控制输入。

## 把两个新增字段分开试

旧键由章节标识、完整的扁平标题对象和该章节 HTML 组成。假设标题的 `html` 是罪魁祸首，只把它移出键，结果会好吗？

```bash
python3 -I -B replay/isolate_fields.py
```

脚本读取同一份旧缓存，在新版渲染结果上分别选择四组字段。除了指定的两个字段，章节 ID、正文和标题的 `id / level / name` 始终保留。逐个比较实际值计算应更新的集合，再和指纹算出的集合核对，而不是拿同一段指纹逻辑证明自己正确。

| 保留 html | 保留 data-toc-label | 旧文档重建数 | 第二批文档重建数 |
|:---:|:---:|---:|---:|
| 是 | 是 | 9,957 | 10,190 |
| 否 | 是 | 9,957 | 10,190 |
| 是 | 否 | 9,957 | 10,190 |
| 否 | 否 | 4 | 740 |

只删一个字段不会有任何改善。两个都不放进键，旧文档还要重建四节。进一步查看 `replay/records/reports/evidence.json` 的 `cases.same.whitespace`，可以看到一处中文标题中的 `Bearer··JWT` 变成了 `Bearer·JWT`（这里用 · 标出空格），另有两处韩文标题和一处俄文标题。分词后结果没变，但索引也保存标题原文。把这四条强行当作相同，会留下过期的展示文本。

修复相当于在指纹之前插入一个字段投影节点：

```python
def project(headings):
    return {
        key: {name: h[name] for name in ("id", "level", "name")}
        for key, h in headings.items()
    }
```

这不是把所有缓存键简化成三个字段。章节标识和正文仍分别参与指纹，只是标题对象不再携带消费者不用的字段。点开[修正后的拓扑](https://windsup516.github.io/TraceDiff/field/#view=map&mode=fixed&lang=zh)，可以看到新增的 `project` 节点和改变了的依赖边。以后如果索引开始展示自定义目录标签，就必须把该字段纳入契约，并考虑旧缓存的迁移。

## 用 Python 独立复算 180 份计时

前面一对业务记录方便定位，但单次执行不能回答性能变化是否持续。为了比较三组执行，每组预热一次，随后把三种策略的六种顺序依次轮换，重复十轮。每轮仍从相同的旧缓存出发，不能让第一种策略把后两种的缓存预先修好。

下面的脚本只读 JSONL，不导入 TraceDiff。它从每次运行的结束记录取总耗时，另取分词阶段写入条数，确保不同轮次真的做了预期的工作。这里使用最近秩分位数；样本数为 60 时分别取升序第 30 和第 57 个值，不是对中间两项取平均。

```python
import json
from pathlib import Path
from math import ceil

def read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

def nearest(xs, p):
    return sorted(xs)[ceil(p * len(xs)) - 1]

root = Path("replay/records/times")
for group in ("baseline", "upgrade", "fixed"):
    walls, work, run_ids = [], set(), set()
    for path in (root / group).glob("*.jsonl"):
        *nodes, end = read(path)
        assert end["type"] == "run_end" and end["status"] == "ok"
        assert len(nodes) == end["node_count"]
        run_ids.add(end["run_id"])
        walls.append(end["duration_ms"])
        stage = next(n for n in nodes if n["node_id"] == "tokenize")
        work.add(stage["output"]["rows_written"])
    assert len(run_ids) == len(walls) == 60
    print(group, sorted(work), nearest(walls, 0.50), nearest(walls, 0.95))
```

| 指标，单位 ms | 基线 | 直接升级 | 修正键 |
|---|---:|---:|---:|
| 更新和检索 P50 | 167.450 | 362.201 | 169.596 |
| 更新和检索 P95 | 173.262 | 368.749 | 179.120 |
| 分词重建 P50 | 0.349 | 170.571 | 0.507 |
| 合并倒排表 P50 | 97.956 | 118.213 | 95.301 |

这份计时来自 macOS arm64、CPython 3.12.13，含 SDK 记录、索引更新和 64 条查询，不含文档加载、Markdown 渲染或逐行追踪。它描述的是一次批次的延迟，不是单次搜索延迟。每个阶段自己的 P50 不一定取自同一轮，**不能把各阶段的 P50 加起来作为总耗时**。

还有一个不直观的结果：修正后分词几乎不用时间，但完整任务仍要约 170 ms。为什么？这个例子只对章节行做增量更新，合并时仍遍历全部记录构建倒排表。若要继续做性能工作，应当单独验证增量维护倒排表的收益和删除语义，而不是声称整个索引都已经按变化量更新。

## 沿着依赖库追到具体代码行

要查两个字段的来源，没必要对一千篇文档全部打开逐行计时。选择 `ko/docs/tutorial/request-files.md`，让两版 Python-Markdown 分别跑一次，在独立进程使用 `run --source --lines` 记录。先确认直接执行和跟踪执行的标准输出相同，再看[合并后的调用图](https://windsup516.github.io/TraceDiff/field/#view=code&lang=zh)：254 个执行节点、325 条调用关系、36 个变更符号。

在 [TocTreeprocessor.run](https://github.com/Python-Markdown/markdown/blob/3.9/markdown/extensions/toc.py#L383-L397) 中，第 396、397 行各有 8 次行事件。函数确实跑过，但第 385、387、389 行没有事件。这几行属于自定义标签处理。补充一个带属性的标题：

```markdown
## Corpus ingestion {data-toc-label="Search index"}
```

[补测记录](https://windsup516.github.io/TraceDiff/field/#view=code&lang=zh&tab=lines&probe=label)里三行各执行一次。注意两件事：行事件只能证明对应位置被执行，不能代替断言返回值；其他改动还有未命中项，因此严格覆盖检查依然应该退出 1。若只看函数调用次数，这个分支盲区很容易被忽略。源码探针和批量计时是两套独立记录。

### 在原版看板里看这 254 个节点

解压[复现包](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0-field-kit.zip)，打开 **`replay/runtime/TraceDiff.html`**，不是顶层的案例导览。点击「导入 JSONL」，依次选择 `replay/records/source/` 中的 `doc-3.5.2.jsonl` 和 `doc-3.9.jsonl`，点击「开始对比」。在桌面版调用图的「定位节点」里输入 `TocTreeprocessor.run`，按回车。

![原版看板将 254 个节点中的 5 个显示在当前视口，共 6 条边](screenshots/react-flow-neighborhood.png)

为什么只有 5 个节点？选中函数之外，上游是 `Markdown.convert`，下游显示三个相邻函数。箭头比一棵五节点树多两条，因为其中两个下游也被 `Markdown.convert` 直接调用。**从某函数可达，不等于仅由它调用。** 缩小显示范围时，看板不会用虚构的直连边代替省略的路径。点「导出报告 → JSON」仍能在 `nodes` 和 `edges` 中找到全部 254 个节点、325 条边。

还有一种容易误判的情况：两次运行分别是 `A → B` 和 `B → A`，合在一起却有环。报告保留两条边，合并视图优先画目标的方向。会形成环的历史边带有 `layout: false`，切到「基准」仍能看到它。下方有[独立复现](#graph-replay)，以及穷举四个带标签节点的全部 294,849 对有向无环图来检查合并规则的脚本。

<a id="rank-depth"></a>

## 给修复写一个能失败的测试

只按路径和锚点组成的章节 ID 复用，原文档上可以做到零重建，64 条排名也没变。可它已经漏了上面四条标题更新。如果用同一批语料调好参数，又只用同一批查询来验收，很容易把这个策略保留下来。

换用 [FastAPI 0.116.1 文档](https://github.com/fastapi/fastapi/tree/0.116.1/docs)，旧缓存不动。新快照新增 23 页、修改 52 页。细分到章节，243 个键是新的，497 个已有键的输入发生了变化，另有 10 个旧键消失。正确策略重建 740 节，复用 9,450 节，删除 10 节。**497 个输入变化不等于 497 个最终存储差异。** 例如，正文中的 HTML 格式变化可能被分词前的清理步骤消除。实际对照全量重建，ID 方案留下 391 条过期记录，影响 13 条有序查询结果。

再次用标准库检查。下面直接读压缩包里每个查询的实际输出，不用看板上汇总的数字：

```python
import json
from zipfile import ZipFile

with ZipFile("replay/records/checks.zip") as z:
    def ranks(policy, q):
        path = f"checks/update/{policy}-q-{q:02}.jsonl"
        row = json.loads(z.read(path).splitlines()[0])
        return row["input"]["query"], row["output"]

    wrong = []
    count_only = 0
    by_depth = [0] * 5
    for q in range(1, 65):
        query, expected = ranks("oracle", q)
        name, actual = ranks("id-only", q)
        assert name == query
        assert ranks("fixed", q) == (query, expected)
        count_only += len(actual) != len(expected)
        for k in range(1, 6):
            by_depth[k - 1] += actual[:k] != expected[:k]
        if actual != expected:
            wrong.append(query)
        if query == "middleware order":
            print("full:", expected[3:])
            print("cached:", actual[3:])
    print(len(wrong), "of 64")
    print("count only:", count_only, "ordered top-k:", by_depth)
    assert count_only == 0 and by_depth == [2, 4, 8, 11, 13]
```

以 `middleware order` 为例：前三名相同；第四名本应是 `en/docs/release-notes.md#docs_2`，错误版本却给出 `en/docs/reference/middleware.md#middleware`，第五名也跟着改变。如果只检查第一名或者返回条数，这条用例会误过。

把同一组输出交给六种断言，结果差别有多大？下表的列是**替代方案，不是相加的六组查询**。按顺序比较前 k 项，不足 k 项就比较整个列表。

| 更新后的 64 条查询 | 仅比条数 | 前 1 名 | 前 2 名 | 前 3 名 | 前 4 名 | 前 5 名 |
|---|---:|---:|---:|---:|---:|---:|
| 发现偏差的查询数 | 0 | 2 | 4 | 8 | 11 | 13 |
| 相对完整返回列表漏掉的偏差 | 13 | 11 | 9 | 5 | 2 | 0 |

如果下游读取五个片段，只比较第一名就会漏掉 **11 条**。反过来，如果应用只展示一个结果，不应仅凭第五名改变就拦截发布。这里验证的是缓存能否复现全量结果，不是评价检索相关性。可以[直接查看第四、五名发生变化的记录](https://windsup516.github.io/TraceDiff/field/#view=gate&lang=zh&corpus=update&policy=id-only)，再把策略切到「修正缓存键」。

## 放进 CI 时，分开判断正确性和性能

在每个快照上，分别核对 25 个目录和 64 个查询。目录检查比较应失效的键集合、移除集合及最终存储内容；查询依次比较最多五个章节 ID，62 个查询返回 5 项，另两个分别只返回 1 和 2 项。排序先按分数降序，再按章节 ID 打破平局。参考实现绕开缓存做全量重建，另用直接比较输入值来判定应重建范围。

| 策略 | 原文档 | 更新文档 | 两组业务检查 |
|---|---:|---:|---:|
| 完整标题对象 | 64/89 | 64/89 | 128/178 |
| 只按章节 ID | 86/89 | 67/89 | 153/178 |
| 只保留消费字段，同时保留正文与章节标识 | 89/89 | 89/89 | 178/178 |

直接升级没有产生错误的检索排名，为什么会失败？因为测试还约定了不应重建未变的章节。若你的服务允许每晚全量重建，就不应照搬这个约束。类似地，修正后把原始内部输出逐字段作严格比较，仍会因为多出的元数据而失败。**业务结果一致、内部实现没有变化、改动行均命中，是三种不同断言。**

解压后从顶层目录运行：

```bash
# 用原版 CLI 重算保存的记录，验证预期通过和预期失败
python3 -I -B replay/verify.py

# 用固定文档及原版依赖重建索引并检查业务结果
python3 -I -B replay/replay.py

# 可选：另存一批新计时；my-run 必须不存在
python3 -I -B replay/replay.py --samples 60 --save my-run
```

对这组保存的计时，要求 P50、P95 都超过 20% 且多出 5 ms，直接升级会触发回退检查，修正后通过。两项配置不是普遍的性能标准。它们也不是统计显著性检验。换机器、负载或者业务目标，需要重新定义什么变化值得拦截。

本实验的全量重建和增量更新共享分词器与 BM25 打分器，所以只能证实缓存策略有没有偏离参考，不能证明相关性更高。想迁移到自己的项目，先找一个会把工作量传给下一步的边界：数据库返回的记录数、缓存未命中数、模型实际接到的文档片段数，或者一次请求触发的工具调用次数。把这个计数与结果一起记录，再用第二组会改变输入的样本反测。这样会比只给热点函数设耗时上限多回答一个问题：**是每次做得更慢了，还是突然做了更多次？**

---

## English

**All 64 rankings matched. Why did an incremental index start rebuilding every section?**

[Interactive case study](https://windsup516.github.io/TraceDiff/field/#view=map&lang=en) · [Inspect the changed lines](https://windsup516.github.io/TraceDiff/field/#view=code&lang=en&tab=lines) · [Try the stale-cache counterexample](https://windsup516.github.io/TraceDiff/field/#view=gate&lang=en&corpus=update&policy=id-only) · [Replay kit](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0-field-kit.zip)

A local BM25 index kept the same warm cache across a Python-Markdown upgrade from 3.5.2 to 3.9. Its 1,014 public FastAPI documentation files produced byte-identical HTML, and all 64 ordered result lists matched. Median index update plus retrieval time rose from **167.450 to 362.201 ms**. This is an experiment with a separate consumer of Markdown output, not a FastAPI incident or a parser benchmark.

Start at the slowest stage. Reindexing wrote **0 rows before and 9,957 after**. The tokenizer had a different workload, not just a different duration. Follow the dependency edges upstream through the invalidation plan and cache keys. The first stage with identical *recorded* input and changed output is the table of contents. The input captures a document manifest; it does not include everything about the environment. The trace suggests where to look, not what must be causal.

The consumer keyed each section on its identity, its HTML body and the entire flattened heading object. The newer parser included two extra properties: `html` and `data-toc-label`. Either one, even an empty string, invalidated the whole cache. There are four possible combinations of these properties. Run `python3 -I -B replay/isolate_fields.py` to test all of them on both snapshots. Excluding both but keeping the fields the application uses left just four title whitespace changes. The median returned to **169.596 ms**. The index still rebuilds postings from the full row set.

The second snapshot exposes a bad fix. Reusing every entry with the same ID misses edits to existing sections. Compared with a clean rebuild, this left **391 stale rows** and changed **13 out of 64 rankings**. Try `middleware order`: the top three entries still match, but the fourth and fifth differ. The corrected strategy rebuilt 740 sections, reused 9,450 and removed 10. Across both snapshots it passed all 178 business checks. The clean build shares tokenization and scoring code with the candidate; the comparison tests cache correctness, not search quality.

**What does a passing assertion cover?** With ID-only reuse on the second snapshot, comparing only list lengths caught none of the 13 differences. Checking ordered prefixes of length 1 through 5 caught **2, 4, 8, 11 and 13** respectively. These are nested checks on the same 64 queries, not separate samples. If a downstream component consumes five results, testing just the first misses 11 changes. The [ranking snippet](#rank-depth) recomputes this from the recorded output lists.

**How to reproduce.** Unzip the kit. The three standard-library Python snippets above can each be run from its root. The first runs the bundled wheels in separate processes, the second computes nearest-rank percentiles from the 180 saved traces, and the third compares the ordered result lists in the contract archive. For all checks run `python3 -I -B replay/verify.py`. To recompute the index from source documents run `python3 -I -B replay/replay.py`. To take new measurements add `--samples 60 --save my-run` with a new output directory.

The original warm trials rotated the six permutations of three strategies, 60 trials per strategy, on CPython 3.12.13 / macOS arm64. They included SDK recording and excluded loading and rendering. A separate single-document probe captured source-line events. It is not part of the timing benchmark. The original v0.4.0 viewer and CLI, the case-specific guide and its source code, raw records, upstream references and licenses are all in the kit.

### Reading an execution diff in React Flow

The [replay kit](https://github.com/windsup516/TraceDiff/releases/download/v0.4.0/TraceDiff-0.4.0-field-kit.zip) contains two HTML files. Open **`replay/runtime/TraceDiff.html`** for the released viewer, not the guide at the top level. On desktop, choose **Open JSONL**, load `replay/records/source/doc-3.5.2.jsonl` and `doc-3.9.jsonl` in that order, click **Compare files**, and search for `TocTreeprocessor.run` in **Find node**. Press Enter.

![The released viewer showing one neighborhood from a 254-node report](screenshots/react-flow-neighborhood.png)

The call graph says **5/254 nodes · 6 edges**. Why six edges on five nodes? Two callees of the selected function are also called directly by `Markdown.convert`. A tree would either duplicate those nodes or hide those extra calls. This [neighborhood view](../frontend/src/Topology.tsx#L286-L356) takes at most three direct neighbors per side, then uses recorded layout edges between the selected nodes. It does not invent shortcuts through omitted nodes. **Export → JSON** still contains 254 nodes and 325 edges.

<a id="graph-replay"></a>

### What if the union is cyclic?

This is a separate synthetic check, not an event from the Markdown runs. In an empty directory, save the following as `reorder.py` and run `python3 reorder.py` once. The script refuses to overwrite either trace.

```python
import json
from pathlib import Path

for version, order in [('base', 'AB'), ('target', 'BA')]:
    meta = dict(schema_version=1, version=version, case_id='reorder',
                run_id=version, status='ok')
    rows = [dict(meta, type='node', node_id=k, name=k,
                 parent_id=order[i-1] if i else None, input={}, output={},
                 start_us=1000*i, latency_ms=1, error=None)
            for i, k in enumerate(order)]
    rows.append(dict(meta, type='run_end', node_count=2, duration_ms=2,
                     started_at='2026-01-01T00:00:00Z'))
    with Path(version+'.jsonl').open('x', encoding='utf-8') as f:
        for row in rows:
            print(json.dumps(row), file=f)
```

Open `base.jsonl` and `target.jsonl` in the [released viewer](https://windsup516.github.io/TraceDiff/?lang=en). **Base** shows A → B. **Target** and **Merged** show B → A. Each run is a DAG. The union is not. **Export → JSON** retains the evidence:

```json
[
  {"source":"A","target":"B","status":"removed","layout":false},
  {"source":"B","target":"A","status":"added","layout":true}
]
```

[Python](../tracediff/engine/topology.py) and the [browser comparator](../frontend/src/standalone.ts#L567-L601) prioritize target edges, then consider old-only edges in a deterministic order. An old edge is excluded from merged layout if it would close a directed cycle. The report raises `HISTORICAL_CYCLE`; the edge remains in the data and in the Base view. This is a display policy, not a minimum-edge-removal algorithm. The [topology tests](../tests/engine/test_topology.py) include the reversal as T08.

<details>
<summary>Check all 294,849 ordered pairs of four-node DAGs (Python, no extra packages)</summary>

Run this from the repository root with `python3` (3.10+; assertions enabled). Every acyclic graph is a subset of some topological ordering. Enumerate all 24 orders independently of the merge implementation and deduplicate their subgraphs. This yields 543 distinct labeled DAGs. For each ordered pair, check the report, the edge classifications, preservation of the target DAG, and that restoring any excluded edge would form a cycle. These tiny graphs test logic, not rendering speed.

```python
"""Check the layout projection for every ordered pair of DAGs on four labels."""

from itertools import permutations, product
from tracediff.engine.topology import merge_edges

labels = "ABCD"
arcs = list(permutations(labels, 2))
# A small independent oracle: exactly the subgraphs of the 24 total orders.
dags = set()
for order in permutations(labels):
    forward = [e for e in arcs if order.index(e[0]) < order.index(e[1])]
    for bits in product([False, True], repeat=len(forward)):
        dags.add(frozenset(e for e, keep in zip(forward, bits) if keep))


def index(edges):
    return {
        k: {"parent_id": None, "depends_on": sorted(a for a, b in edges if b == k)}
        for k in labels
    }


graphs = [(edges, index(edges)) for edges in dags]
cycles = 0
for (old, left), (new, right) in product(graphs, repeat=2):
    result = merge_edges(left, right)
    report = {(e["source"], e["target"]) for e in result}
    drawn = frozenset((e["source"], e["target"]) for e in result if e["layout"])
    assert report == old | new and len(result) == len(report)
    for e in result:
        arc = e["source"], e["target"]
        status = (
            "unchanged" if arc in old & new else "added" if arc in new else "removed"
        )
        assert e["status"] == status
    assert new <= drawn and drawn in dags
    assert (drawn != report) == (old | new not in dags)
    assert all(drawn | {edge} not in dags for edge in report - drawn)
    cycles += (old | new) not in dags

print(len(graphs), len(graphs) ** 2, cycles)
```

Expected: `543 294849 231362`. The last number counts pairs whose union contains a cycle. It says nothing about how frequently this happens in applications.

</details>

*作者自研项目的公开实验，使用 AI 协作编写和整理，含可运行的校验代码。导览不是新版产品界面。 / Author’s project, developed and documented with AI assistance. The guided replay is distinct from the released viewer.*
