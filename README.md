# CausalHarness

一个用测试反馈修复 Python 函数的 Coding Agent。**第一次写错后，把失败用例交给模型，能比让它再写一次多解决多少题？代价是多少？**

> 当前可运行离线演示和单题修复。批量对照实验和真实模型结果正在准备中。查看 [开发计划与验收标准](./PROJECT_BLUEPRINT.md)。

## 快速体验

使用 Python 3.11 或以上版本。从仓库根目录安装后，演示不需要网络、密钥或模型。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
causalharness demo
```

运行真实任务前，请先启动本地 OpenAI 兼容模型服务。默认使用 Ollama 的 `http://127.0.0.1:11434/v1`，可通过 `CAUSALHARNESS_BASE_URL` 修改。首次执行 `setup` 会下载并校验 CPython WASI。

```bash
causalharness setup
causalharness run examples/is_sorted.json --model qwen2.5-coder:7b --strategy repair
```

运行结果保留在 `runs/`，记录可能包含题目和模型输出，请勿直接公开。

## 一次修复会发生什么

假设开发者要求实现 `is_sorted(xs)`，判断整数列表是否按非递减顺序排列，允许相邻元素相等。

初稿通过了 `[1, 2, 3]` 和 `[3, 1]`，却在重复元素上失败。测试工具把下面这条反馈交给模型。

```text
is_sorted([1, 1, 2])
expected: True
actual:   False
```

模型只需修改比较条件。

```diff
 def is_sorted(xs):
-    return all(a < b for a, b in zip(xs, xs[1:]))
+    return all(a <= b for a, b in zip(xs, xs[1:]))
```

Agent 重新运行全部公开用例，保留初稿、失败信息、代码差异和调用开销。最终代码再交给独立评测器。即使公开用例全部通过，也可能有遗漏的边界条件。

## 如何判断反馈有没有用

三种策略从**同一份初稿**出发。公开测试通过时，三者都直接提交。遇到断言失败或运行异常时，三者的处理方式才有区别。

| 策略 | 公开测试失败后 | 最多调用模型 |
| --- | --- | ---: |
| `direct` | 提交初稿，作为基线 | 1 次 |
| `retry` | 带上题目和初稿，告知未通过，允许修改一次 | 2 次 |
| `repair` | 在 `retry` 的输入上增加失败用例、期望值和实际值 | 2 次 |

比较 `repair` 与 `retry`，看具体报错能否帮助模型修复代码。比较 `repair` 与 `direct`，看额外调用换来的通过率变化。报告同时列出每题 token 用量、耗时，以及哪些题改对了、哪些题改错了。

## 运行流程

```mermaid
flowchart LR
    A[题目与公开用例] --> B[生成初稿]
    B --> C[隔离执行公开测试]
    C -->|通过或停止| D[冻结提交代码]
    C -->|失败且允许修改| E[按策略构造提示]
    E --> F[生成一次修改]
    F --> G[复测公开用例]
    G --> D
    D --> H[独立评分]
    H --> I[逐题对比报告]
```

评分用例和结果只进入报告。模型在修复时只能看到公开测试的反馈。

## 使用方式

- **离线演示**用固定响应走完一次失败、修复和复测，无需模型密钥。可逐步查看每轮输入、工具返回和代码差异。
- **本地运行**支持从命令行提交一道 Python 题，调用 Ollama 上的 Qwen2.5-Coder 或其他兼容模型，导出代码和运行记录。
- **批量评测（计划中）**在固定的 [EvalPlus](https://github.com/evalplus/evalplus) 任务子集上比较三种策略，支持从汇总表追溯到单道题。

首版只处理单函数任务。多文件修改、自动安装依赖以及任意 Shell 命令均不在首版范围内。

## 参与开发

从 [项目蓝图](./PROJECT_BLUEPRINT.md) 中选择一项未完成的任务。提交问题时，请附最小复现输入、预期行为和实际行为。分享运行记录前，请删除密钥、私有代码和本机路径。
