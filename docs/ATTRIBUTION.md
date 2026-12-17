# 数据来源和第三方声明

- [HumanEval](https://github.com/openai/human-eval) 提供原始编程题。模型输出可能复述题面或函数文档。相关部分保留 [OpenAI 的 MIT 许可声明](licenses/HumanEval.txt)。
- [EvalPlus](https://github.com/evalplus/evalplus) 和 [HumanEval+ v0.1.10](https://github.com/evalplus/humanevalplus_release/releases/tag/v0.1.10) 提供扩展测试输入。评测使用自编的用例筛选和评分代码。完整数据由用户按需从上游获取。参见 [EvalPlus 仓库的 Apache 2.0 许可证](licenses/EvalPlus.txt)。
- [Qwen2.5-Coder-7B-Instruct](https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct) 是本次实验使用的模型，权重来自 [MLX 社区的 4-bit 版本](https://huggingface.co/mlx-community/Qwen2.5-Coder-7B-Instruct-4bit)。仓库不分发模型权重。
- [CPython WASI build](https://github.com/brettcannon/cpython-wasi-build/releases/tag/v3.15.2) 由 setup 命令按需下载。执行器使用 [Wasmtime](https://github.com/bytecodealliance/wasmtime-py)。归档中的 CPython 许可证随上游下载保留。

本页仅列出第三方来源与声明。项目本身暂未指定再分发许可证。
