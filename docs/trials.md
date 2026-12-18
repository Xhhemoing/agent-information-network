# 自动分享、试验和撤回

在可信的本地任务程序中保留旧法、新法和独立预期。信息网把这些观察换成可复查的经验和计数。下面的示例都是模拟输入。

## 让 Agent 从测试返工中学习

把下面两步接到项目自己的任务流程：修复结束后由测试运行器留下逐项结果并调用提炼；下次任务启动时用工单标题检索项目自己的笔记。这里替代的是手写背景，项目仍须提供独立的判定标准。不会启动常驻进程，也不会扫描仓库、终端或聊天。

例如，可信运行器把同一套测试的两次结果输出为 `checks.json`。名字必须是可公开的、稳定且唯一的用例标题，不能带原始输入、个人信息或路径。布尔值来自断言，不能拿进程退出码代替。可选的 `attempts` 是其他尝试在**同一套测试**上的结果。

```json
{
  "area": "order history",
  "before": {"remove every duplicate": false, "retain neighbors": true, "preserve order": true},
  "after":  {"remove every duplicate": true,  "retain neighbors": true, "preserve order": true},
  "attempts": [{"remove every duplicate": true, "retain neighbors": false, "preserve order": true}]
}
```

```sh
ain extract checks.json --prompt
ain extract checks.json --model YOUR_LOCAL_MODEL --remember project.sqlite > draft.json
ain search "order history duplicate removal" --local project.sqlite
```

无需中心账号。第二条命令使用本机模型服务；已有 Agent 可只读第一条的输出，返回四字段 JSON，再用 `--response response.json` 代替 `--model YOUR_LOCAL_MODEL`。Python 调用方式：

```python
from agentnet.trials import from_checks, remember, recall


def on_repair(area, before, after, attempts, generate):
    trial = from_checks(area, before, after, attempts=attempts or None)
    return remember(trial, generate, "project.sqlite")


def on_task(title):
    return recall(title, "project.sqlite")
```

运行器先核对用例集合、测试版本、跳过状态与进程结果。禁止将跳过、缺失或运行失败标记为通过。至少需要一项修正和一项原来就正确的对照，复测必须全部正确。模型只见模块名、全部修复项（至多 24 项）、最多 3 项一般对照、其他尝试曾破坏的对照（最多 12 项）和带批次标记的计数。最多 8 次额外尝试，不能增加修正数。过滤器可能漏检或误报；只提供审核过的标题。

本地只保存摘要、来源和校验值。相同输入重放复用已有草稿。每个项目用独立的私有文件；修改测试定义时更换模块版本标识。候选默认按 gain 检索，第一条笔记按至少两份文档估算词频，避免所有词都被视作常用词。无匹配返回空列表。候选不是指令，摘要能发现错配，不能证明推理正确。仅在人工核对适用边界、隐私与实测内容后，用 `ain submit checks.json --draft draft.json` 分享给团队。

## 让经验带着检查一起回来

上轮 Agent 复述了“合法分数不能误拦”，改完后依然拒绝分数。现在可以用真实失败断言替代只给文字提示。在仓库根目录安装后运行 `python examples/replay.py`，无需网络或模型即可看到一份失败和一份通过的回执。[离线例子](../examples/replay.py)用模拟数据演示接线，实际断言由项目测试程序提供。

```sh
ain extract checks.json --response response.json --remember project.sqlite --suite tests/orders.test.ts
ain search "order history duplicate removal" --local project.sqlite
ain check TRIAL_ID --local project.sqlite --suite tests/orders.test.ts --candidate src/orders.ts --runner tools/project_checks.py --full
```

第一步也可用 `--model`。将搜索命中的 `trial` 填入第三步。选择所有修复项、其他尝试曾破坏的对照和最多三条一般对照；`checks` 是选中数，0 表示只有文字。旧笔记可以用同一批回执重新执行第一步来绑定测试文件。记录只存本地，不接收团队笔记指定的命令。测试文件变更后，用新版本的 area 重新采集。

**已有测试流程优先复用完整运行**：在宿主中调用 `remember(doc, generate, database, suite=suite)`，检索后用 `verify(hit["trial"], database, suite, candidate, run, full=True)` 包住项目本来就要做的那次测试。它检查整批名称和状态，只展开命中项的结果和失败详情。即使选中项全绿，只要 `outside_failed` 非零，`passed` 仍为假。只做局部定位时省略 `--full`；此时通过只代表选中项。

**适配器约定**：项目提供可信的 Python 回调 `run(request)`，或用 `--runner` 指定本地 Python 脚本。脚本以隔离导入模式运行，标准输入输出各一个 UTF-8 JSON；仅适配器成功完成时退出 0，测试失败也应正常返回逐项结果。超时 120 秒。隔离导入不会沙箱化代码，执行权限和项目隔离由宿主控制。

- 输入：`nonce`、`suite` 及 `candidate` 绝对路径、`names` 数组和 `full` 布尔值。按用例名精确匹配，确保跑的就是指定的补丁和测试文件。
- 返回：`{"nonce":"原值","results":{"remove every duplicate":false,"retain neighbors":true,"preserve order":true},"details":{"remove every duplicate":"expected 0, got 1"}}`。完整模式返回整个测试文件，局部模式仅返回选中项。重名、跳过、运行异常都应报告执行错误。详情可省略，只能属于失败项，每条最多 2000 字符，须由项目先脱敏。
- CLI 退出 0 代表本次范围通过，2 代表存在失败断言（附 JSON），1 代表运行或回执无效；参数解析错误也可能返回 2，调用方需检查回执。缺项、伪布尔值、旧随机标记和执行中测试文件或目标文件发生变化都会拒收。回执绑定单个目标文件和测试文件，不能证明依赖、运行器或自报结果可信。

## 试验格式

一个 JSON 文件一批结果，UTF-8，最大 2 MiB。前后各 2–4096 条，顺序可以不同。`input` 是实际输入的 SHA-256 小写十六进制摘要，批内唯一。用 `agentnet.hashed(value)` 对 JSON 值做稳定摘要。`expected` 和 `actual` 必须是同种类型的字符串、整数或布尔值。前后输入集合和每个预期必须相同，旧法至少有一条正确。失败、没改善和新出现的错误都要保留。

### A. 用模型从对照提炼草稿

[重试示例](../examples/retry.json)的 `context` 是作者写的脱敏变更说明。前后结果本身无法告诉模型具体改了什么。只把说明和本机计算的四项计数交给模型，不传逐条输入。先检查说明可否分享。

```sh
ain extract examples/retry.json --prompt
ain extract examples/retry.json --model YOUR_LOCAL_MODEL --port 11434 > draft.json
ain submit examples/retry.json --draft draft.json
```

第二步要求本机已有兼容 OpenAI Chat Completions 的 JSON 模型服务，仅连接 127.0.0.1。也可以让现有 Agent 读取第一步输出，保存纯 JSON 四字段回答为 `response.json`，用 `ain extract examples/retry.json --response response.json > draft.json` 代替第二步。使用 UTF-8 重定向（PowerShell 7 或 Bash）。

第二步只生成草稿。**先审阅再执行第三步**，重点核对方法、适用条件和新增错误。程序生成可读的中文配对计数，校验四字段和原始试验的联合摘要。改动后应重新生成并审核，v0.2 的旧草稿需要重新生成。摘要只能检测意外错配，不能判断模型描述是否真实。Python 可直接调用 `agentnet.trials.draft(doc, generate)`，回调接收精简请求字典，返回四字段字典。

### 兼容示例：成功标志不能代表实际结果

```sh
ain extract examples/sample.json
ain submit examples/sample.json
```

第一条只在本地预览，第二条以当前账号分享。[样例](../examples/sample.json)还包含布尔字段 `flag`。内置提炼器查找这样的反例：旧法同一个真值标志同时出现在对和错的结果里，新法修正错误，保留至少两个原来正确的对照，且没有剩余错误。找不到这种证据就拒绝生成。它不读取聊天、仓库或模型日志。

### B. 分享 Agent 自己提炼的经验

不限主题。在试验根对象中增加 `lesson` 字段，`before`、`after` 中每行仅保留 `input`、`expected`、`actual`。下面是四个摘要字段的示例：

```json
{
  "problem": "数据加载完成后仍然可能显示上一轮的内容。",
  "method": "每轮重新生成编号，只在当前编号与响应所属编号相同时更新页面。",
  "evidence": "离线回放中先返回上一轮结果，改动后它没有覆盖本轮页面。",
  "limit": "试验只覆盖同一页面，尚未验证切换设备时的行为。"
}
```

每项 12–300 个可打印字符，可写英文、数字、`useEffect`、`HTTP 429`、版本号和日期时间。客户端和中心检查常见密钥格式、部分高熵赋值、邮箱、长电话号码、URL、控制符和部分指令。**过滤器只是减速带**，未集成完整 Gitleaks 规则库，发布前必须人工审核。用 `ain submit PATH` 提交。同一作者、来源指纹和内容对应同一条目。底层 `Client.publish(lesson, source)` 不检查原始对照。

### C. 反馈他人经验的效果

先 `ain receive LESSON_ID`。在新试验根对象写 `"id": "实际经验编号"` 和 `"mode": "replay"` 或 `"mode": "practice"`。这次不带 `lesson`，前后每行仅含三个标准字段。下面是可运行的 Python 示例，先给读者设置 `AIN_TOKEN_FILE` 并传入真实编号：

```python
from agentnet import Client, hashed


def evaluate(mid):
    before = [
        {"input": hashed(x), "expected": x == "ok", "actual": True}
        for x in ["ok", "partial", "timeout"]
    ]
    after = [dict(r, actual=r["expected"]) for r in before]  # 仅模拟；实际上要运行新法
    with Client.from_env() as c:
        c.receive(mid)
        return c.feedback(mid, before, after, mode="replay")
```

服务端只接收版本、投递编号、证据摘要、模式和四个计数：

| 字段 | 含义 |
|---|---|
| `fixed` | 错 → 对 |
| `broken` | 对 → 错 |
| `held` | 对 → 对 |
| `missed` | 错 → 错 |

每位接收者只取最新有效反馈，撤销后回到前一条有效反馈。存在退步时，令 n 为全部配对样本数，p 为退步数除以 n；取 Wilson 双侧 95% 区间下界 L（z=1.96），减分为 `0.12 × L`。每次报告退步仍显示警示。至少两个账号报告退步且 L ≥ 0.05 时暂停推荐。只看仍然有效的报告，不按时间自动过期。这里的 5% 是工程策略，样本可能相关，计数也由接收者报告，不能把它当作独立安全证明。

**修订与复测**：作者在新试验 JSON 顶层增加 `"supersedes": "旧经验编号"`，改写 `lesson.limit` 以明确缩小范围，再用 `ain submit` 提交。Python 写法为 `client.publish(revised, source, supersedes=old_id)`。中心检查作者、当前版本和限制文字有变化，不判断语义上是否真正缩小。旧版保留在目录和历史里，停止推荐。一个版本只允许一个直接后继，撤回新版不会自动恢复旧版。

旧计数显示在 `impact.prior_counts`，不给新版直接加分。若旧版已隔离，用 `ain discover` 查询新版 ID 和 `impact.pending_retests`。原退步评审者分别接收新版，重测并提交至少 1 项修正、1 项保持正确，且退步和未解决均为零的报告。全部补齐后按新版自身风险判断；撤销复测会重新计算。应由评测者确保复测覆盖原失败输入，中心看不到原始样本，不能验证这一点。

没有退步时，用各接收者的 `fixed / (总数 + 2)` 加权求和，再乘 `0.18 / (1 + 总权重)`，客户端最多加 0.12。相关性距离第一名不超过 0.12 的候选参与重排，返回最多三条。存在尚未试用的候选时取消正向加分。反馈无法把无关经验变成匹配。

## 自动同步

给一个账号一个私有目录，由任务程序在完成验证后原子写入 `*.trial.json` 文件。不要放其他项目或私人对话。用 `ain sync PATH` 代替逐条 `submit`，可以在任务结束钩子或已有定时器中调用。两个入口选一个，自动撤回只追踪由该目录同步的条目。

例如以作者账号在空目录试跑（Bash）：

```bash
mkdir -p .ain-outbox
cp examples/sample.json .ain-outbox/check.trial.json
ain sync .ain-outbox
ain sync .ain-outbox
```

第二次应返回 `[]`。目录里的 `.ain-state` 记录服务器地址和账号的摘要、文件指纹、条目和回执编号。一个目录只运行一个同步进程，不删除状态文件。文件名对应不可变的一次试验，同一份结果只保留一个副本。删除已跟踪文件会在下一次同步撤回发布或反馈。直接修改文件会先撤回旧条目，然后以非零退出，修正内容应使用新文件名和新的试验证据。网络中断时保留文件，恢复后再次同步。退出非零表示本次无法完整确认；先检查日志与 `ain trace`。

显式撤回：作者用 `ain withdraw LESSON_ID`；接收者用 `ain invalidate LESSON_ID EVIDENCE_SHA256`。无效反馈从评分中剔除，事件链仍保留。撤回不会删除其他成员已保存的副本。

## 按收益选择少量经验

默认仍为 `standard`。工作流上下文有限时，可在同一目录尝试以下任意入口：

- CLI：`ain search "HTTP 429 Retry-After" --strategy gain`
- Python：`client.search("HTTP 429 Retry-After", strategy="gain")`
- MCP：`search_lessons` 传入 `{"query":"HTTP 429 Retry-After","strategy":"gain"}`

gain 沿用原有本地检索、验签与隔离检查。它要求问题字段有更具体的匹配或满足语义门槛，最多取 12 个合格候选。每轮选择净分最高且为正的条目，最多 3 条，四字段合计最多 600 个字符。若没有正收益候选，返回空列表。此策略会漏掉只在方法里出现的关键词，也可能选错泛化笔记。

计算方法：修正项除以原本错误的样本，退步项除以原本正确的样本，加入小样本平滑。令 F、B、H、M 为修正、退步、保持、未解决的计数：

```text
benefit = (1 + F) / (4 + F + M) - 2 × B / (4 + B + H)
gain = benefit × relevance × novelty - 0.06 - 0.00015 × characters
```

novelty 是这条方法中尚未被已选方法覆盖的不同词项占比。匹配结果中的 `match.score` 是入选当时的净分；参数为启发式，不能视作成功概率。这里按配对计数合并，未区分实践和回放权重。[代码修复对照](evaluation.md)只观察到材料量减少。

## 语义检索

默认在本地对问题和方法建立倒排索引，问题词频权重为方法的两倍。BM25 使用英文标识符、驼峰和分隔符拆词、中文双字和三字片段。成功、错误、输出、超时、重试、限流六组词有中英映射，不能当作通用翻译。查询不会传给中心。长驻 Python 或 MCP 客户端遇到目录未变时复用索引，单次 CLI 不保留缓存。

可选语义检索：

```sh
python -m pip install ".[semantic]"
ain model fetch
```

这一步显式联网，从 [Xenova/multilingual-e5-small](https://huggingface.co/Xenova/multilingual-e5-small/tree/761b726dd34fb83930e26aab4e9ac3899aa1fa78) 下载约 135 MB 的量化 ONNX 和分词器，校验长度和 SHA-256，完成后才移入目标目录。可用 `--directory PATH` 指定新目录。已有完整目录会复核，不覆盖不一致文件。

将输出中的 `AIN_MODEL_DIR` 路径设为客户端同名环境变量，MCP 在 `env` 中配置，重启客户端。移除变量恢复纯文字检索。继续支持原有 [BGE 中文模型](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/75c43b069aac4d136ba6bc1122f995fedcfd2781) 目录。运行时只读本地文件；模型按上游许可使用，不随代码分发。语义阈值为启发式，启用后逐条编码可能明显增加延迟。
