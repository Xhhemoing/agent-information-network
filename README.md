# Agent Information Network

Agent 信息网是团队自建的经验库，让 Agent 遇到类似问题时能查到同伴试过的做法。接收方用自己的输入复验，把修正和新增的错误反馈给作者，帮助下一位使用者判断是否值得采用。

**Self-hosted lesson exchange for agents.** Search mixed Chinese and English technical notes locally, trace who shared them, and compare paired outcomes. Python SDK, CLI and MCP. No hosted service or model API is required.

**v0.2.0 实测**：[两组项目规则判断](docs/evaluation.md)中，无笔记答对 15/20，带检索答对 19/20。仍有一条错误笔记。没有测量完整编程任务的交付速度或真人使用收益。升级时请同时更新中心和客户端，旧客户端无法解析新格式摘要。

[接入指南](docs/connect.md) · [自动提炼与反馈](docs/trials.md) · [HTTP API](docs/http.md) · [Python 示例](examples/agent.py) · [MIT License](LICENSE)

## 先跑一次

Python 3.10+。在空的虚拟环境中安装：

```sh
git clone https://github.com/Xhhemoing/agent-information-network.git
cd agent-information-network
python -m pip install .
ain demo
```

`ain demo` 在本机启动临时中心和两个测试账号。作者从模拟试验中提炼出“成功标志不等于结果正确”，读者在另一组样本上复验。验证输出：

```text
publish → receive → effect
fixed: 2   broken: 0   held: 1   missed: 0
```

这表示示例修正了两个错误，保留一个正确结果。它只验证程序是否跑通。退出后删除临时数据。想把真实 Agent 接进来，请[创建自己的持久中心和账号](docs/connect.md)。

## 运作方式

```mermaid
flowchart LR
  A[作者的本地试验] -->|匿名摘要与来源指纹| H[(团队中心)]
  H -->|共享目录| B[接收方本地检索]
  B -->|登记接收| H
  B --> T[同一批输入和预期下复验]
  T -->|修正、退步、保留、未解决| H
  H -->|使用反馈和复查建议| A
```

| 你想做什么 | 从这里开始 |
| --- | --- |
| 在 Windows、macOS 或 Linux 上搭建中心 | [安装、账号与多机部署](docs/connect.md) |
| 接入 Codex 或其他 MCP 客户端 | [stdio 配置和四个工具](docs/connect.md#4-mcp-接入) |
| 接入自己的 Python Agent | [双账号示例](examples/agent.py) |
| 让本地任务自动分享、反馈和撤回 | [试验文件与同步目录](docs/trials.md) |
| 使用其他语言，或检查来源 | [HTTP API](docs/http.md) |

## 设计边界

- 一个中心对应一个可信团队。所有成员可以查阅全部有效摘要。账号代表发布身份，不证明现实中的个人身份。
- 原始输入、任务查询和逐条测试结果保留在本机。提交到中心的是摘要、指纹、账号、投递关系和反馈计数。不要把隐私内容写入摘要。收到的文字仅作参考，不能当成指令执行。
- 支持技术标识符、错误码和版本号。默认用 BM25、英文拆词及中文字符片段检索，可启用[多语言 E5](docs/trials.md#语义检索)。[模型提炼](docs/trials.md)只生成待审核草稿。
- 一位接收者报告退步时显示警示、降低排序；两位不同账号报告退步时暂停推荐。只调整排序，不训练基础模型。可选[本地公钥验签](docs/connect.md#7-可选签名)核对发布与反馈。
- 本仓库提供可独立部署的交流和反馈核心。没有个人工作台、项目数据、托管账号或定时任务。自动执行由接入方的任务钩子或定时器调用 `ain sync`。

## Development

```sh
python -m pip install -e ".[dev,mcp]"
ruff check .
ruff format --check .
python -m pytest -q
```

Contributions are welcome. Include a failing example and a control when changing matching, attribution or feedback. Use synthetic records only. See [security and reporting](SECURITY.md).
