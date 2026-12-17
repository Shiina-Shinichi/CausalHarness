# CausalHarness 设计与验收

[项目首页](README.md) · [实验协议](docs/PROTOCOL.md) · [复现步骤](docs/REPRODUCE.md)

CausalHarness 用一个小型 Python 编程任务回答一个具体问题。模型写错后，提供失败样例能否比只通知它失败更有用？首版限定单函数任务、一轮修订和独立评分，便于观察每次决策及其成本。

## 执行路径

```mermaid
flowchart TD
    A[题目与签名] --> B[生成一次初稿]
    B --> C[WASI 公开测试]
    C --> D[Direct 保留初稿]
    C -->|断言失败或运行错误| E[Retry 仅通知失败]
    C -->|断言失败或运行错误| F[Repair 附带具体反馈]
    E --> G[公开复测]
    F --> G
    D --> H[冻结三组提交]
    G --> H
    C -->|无需修订时两组共用初稿| H
    H --> I[独立评分]
    I --> J[配对报告]
```

## 关键边界

| 位置 | 职责 | 约束 |
| --- | --- | --- |
| [模型客户端](src/causalharness/provider.py) | 发送独立 Chat Completions 请求，读取 token | 不跟随重定向，不保留密钥或 HTTP 错误正文 |
| [控制器](src/causalharness/agent.py) | 校验入口函数、生成提示、选择是否修订 | 只接收题面和公开用例，每个策略至多修订一次 |
| [执行器](src/causalharness/sandbox.py) | 为每批输入创建新的 Wasmtime Store | 只读标准库，无宿主项目目录、继承环境或开放网络，缺少运行时直接停止 |
| [客体脚本](src/causalharness/guest.py) | 在 WASI 中运行候选并返回 JSON | 只传入待执行的代码、函数名和参数。期望输出留在宿主 |
| [实验控制](src/causalharness/experiment.py) | 生成、冻结、评分、恢复 | 先落盘所有候选，再运行参考实现。重跑评分不触发重新生成 |
| [统计与报告](src/causalharness/report.py) | 核对同题、同初稿，输出差值和成本 | 基础设施结果缺失时暂停排名，未知 token 不记为零 |

## v0.1 验收清单

| 目标 | 可复核证据 |
| --- | --- |
| 安装后在仓库外运行离线演示 | [CI 中的 wheel 验证](.github/workflows/ci.yml)、[演示动画](docs/demo.gif) |
| 入口错误、修订失败、初稿通过以及模型故障均有明确停止行为 | [控制器测试](tests/test_agent.py)、[服务测试](tests/test_provider.py) |
| 超时、资源耗尽、宿主访问失败后仍能执行下一题 | [真实 WASI 集成测试](tests/test_sandbox.py) |
| 两组修订共享初稿，错误详情只传给 Repair | [策略测试](tests/test_agent.py) |
| 检查点恢复、配对计数与费用口径通过人工构造数据核验 | [实验测试](tests/test_experiment.py) |
| 真实模型使用事先提交的 30 题清单 | [冻结协议](https://github.com/Shiina-Shinichi/CausalHarness/commit/b41df9f)、[首轮结果](reports/pilot/REPORT.md) |
| 版本标签触发独立构建、测试和校验 | [发布流程](.github/workflows/release.yml) |

## 后续决策

如果公开用例漏检占主要失败来源，优先加入独立的边界用例生成分支，比较每多一次调用能发现多少错误。如果有足够多的修订样本，再按失败类型评估有选择的重试。

当每道题只执行一种策略时，现有的同题配对不再可用。届时可在明确的随机探索设计下记录决策概率，检查策略覆盖后再评估 IPW 或双重稳健估计。现有日志无法还原未执行策略的结果。
