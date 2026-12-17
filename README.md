# CausalHarness

[![CI](https://github.com/Shiina-Shinichi/CausalHarness/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Shiina-Shinichi/CausalHarness/actions/workflows/ci.yml)
[English](README.en.md) · [实验报告](reports/pilot/REPORT.md) · [复现方法](docs/REPRODUCE.md) · [架构与验收](PROJECT_BLUEPRINT.md)

**一个用公开测试修复 Python 函数、并能逐题比较修复效果的 Coding Agent。** 首次生成失败时，给模型具体错误详情，能比只告诉它“没通过”多解决多少题？

从同一份初稿出发，CausalHarness 比较直接提交、普通重试和带反馈修复。你可以看到模型改了哪行、有没有通过独立用例，以及为此多花了多少 token。

![离线固定回放。初稿遗漏相等元素，把严格小于改成小于等于后，公开用例从 2/3 变为 3/3。](docs/demo.gif)

上图使用固定响应和测试记录。真实模型结果见下表。

## 首轮实测

Qwen2.5-Coder-7B-Instruct 4-bit · 30 道固定的 HumanEval+ 子集任务 · 26,722 个独立评分输入

| 策略 | 公开测试失败后 | 解决题数 | 平均 token/题 | P95 耗时 |
| --- | --- | ---: | ---: | ---: |
| Direct | 提交原稿 | 18/30 | 307.70 | 8.38 s |
| Retry | 只告知失败，允许修改一次 | 18/30 | 395.80 | 10.32 s |
| Repair | 再提供失败输入、期望与实际值或异常名 | 18/30 | 403.63 | 10.39 s |

**三种策略解出的题完全相同。** 8 道题进入修订，Repair 的 8 份修订代码经提取后都与初稿相同。另有 3 道题通过了公开测试，却没通过独立评分。报告记录了这些失败及成本。样本较小，不能据此断定反馈对其他任务也没有作用。

[下载离线交互报告](https://github.com/Shiina-Shinichi/CausalHarness/releases/download/v0.1.0/report.html) · [逐题数据](reports/pilot/results.csv) · [真实修复案例](docs/CASE_STUDY.md) · [改写提示的后续实验](docs/REWRITE.md) · [留出集交叉对照](docs/VALIDATION.md)

在另外 30 道留出题中，26 道初稿直接通过。其余 4 道里，原提示下两种修订都没有修好题目。明确要求换一种实现后，盲重试修好 2 道，带反馈修好 1 道。样本不足以判断具体错误详情能否稳定提高通过率。

## 快速体验

需要 Python 3.11+。从根目录安装，以下命令适用于 macOS 和 Linux。安装后可离线演示，演示不调用模型，也不执行外部代码。

```bash
git clone https://github.com/Shiina-Shinichi/CausalHarness.git
cd CausalHarness
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
causalharness demo
```

### 接入真实模型

先启动一个兼容 Chat Completions 的模型服务。默认端点为 `http://127.0.0.1:11434/v1`。下例假定 Ollama 已经加载对应模型。

```bash
causalharness setup
causalharness run examples/is_sorted.json --model qwen2.5-coder:7b --strategy repair
```

`setup` 下载并校验 CPython WASI。每次公开测试在新的 Wasmtime 实例中运行，只开放只读标准库，设置时间、内存、指令和输出限制。运行时缺失会直接停止。每次运行都将 `trace.jsonl`、`changes.diff` 和 `final.py.txt` 保存在 `runs/` 下。

### 作为 AI 编辑器安全沙箱插件（MCP）

执行 `causalharness setup` 后，可将 WASI 沙箱与重复失败检测作为标准 MCP 服务接入编程助手。Antigravity 的插件配置见 [.agents/plugins/causalharness-wasi](.agents/plugins/causalharness-wasi/README.md)；在 Cursor、Claude Code 或全局配置中可添加 `causalharness mcp`（提供 `wasi_verify_python` 与 `wasi_compare_implementations` 两个工具）。

运行 `python examples/mcp_demo.py` 可体验一次真实的 MCP 标准输入输出调用。示例先让严格递增判断在重复元素上失败，再拦截重复提交，最后验证修正版并与参考实现对照。示例代码预先写好，无需模型。详见 [工具配置和输出示例](.agents/plugins/causalharness-wasi/README.md)。

### 不需要模型的独立复核

```bash
causalharness setup --benchmark
python scripts/verify_report.py --rescore
```

脚本从已发布的报告提取代码，核对 90 条策略记录、代码摘要和统计结果，再执行其中 87 份有效提交。其余三条对应同一份无法解析的初稿。另复核 16 份探索性修订和留出集的 150 条策略记录，后者按题目与代码摘要去重后执行 34 份。

### 复跑全部对照

按 [复现指南](docs/REPRODUCE.md) 启动 MLX 服务后执行以下命令。使用其他模型时同步修改 TOML 中的模型标识和版本。

```bash
export CAUSALHARNESS_BASE_URL=http://127.0.0.1:18241/v1
causalharness eval --config configs/pilot.toml
```

每次评测先生成并冻结所有提交，再独立评分。用浏览器打开运行目录的 `report.html`，筛选修订题或漏检题，逐行查看代码。服务异常时使用 `--resume` 指定原目录。模型、输入或执行逻辑变化时会拒绝复用旧结果。

## 代码导览

- [控制器](src/causalharness/agent.py) 决定何时修订、何时停止。模型只负责生成代码。
- [WASI 执行器](src/causalharness/sandbox.py) 为每次执行提供独立环境，由宿主比较实际输出和期望值。
- [批量评测](src/causalharness/experiment.py) 保存原子检查点，隔离公开反馈与独立评分。
- [配对统计](src/causalharness/report.py) 核对初稿一致性，分别计算单策略成本和整批实际消耗。
- [MCP 验算服务](src/causalharness/mcp_server.py) 向外部 Agent 暴露隔离沙箱验算、Doctest 解析、差分对拍和 重复失败拦截与 AST 相似性告警。

首版面向本地单函数实验。请勿在宿主机上运行生成代码或直接公开原始日志。远端模型会收到题面、代码和公开反馈。

[贡献指南](CONTRIBUTING.md) · [数据来源与第三方声明](docs/ATTRIBUTION.md) · [提交问题](https://github.com/Shiina-Shinichi/CausalHarness/issues)
