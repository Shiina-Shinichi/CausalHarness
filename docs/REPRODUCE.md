# 复现实验

[返回首页](../README.md) · [实验协议](PROTOCOL.md) · [首轮报告](../reports/pilot/REPORT.md)

## 1. 验证命令行

需要 Python 3.11 及以上版本和 [uv](https://docs.astral.sh/uv/)。以下命令均在仓库根目录执行。只看固定响应的演示时无需下载模型或测试数据。

```bash
uv sync --locked
uv run causalharness demo
uv run causalharness setup --benchmark
uv run pytest -q
```

`setup` 只准备 CPython WASI，`--benchmark` 额外准备 HumanEval+。默认缓存位于 `~/.cache/causalharness`，可以设置 `CAUSALHARNESS_CACHE`。安装文件的校验值见 [assets.py](../src/causalharness/assets.py) 和 [benchmark.py](../src/causalharness/benchmark.py)。

## 2. 启动模型

首轮在 Apple Silicon 上通过 [MLX LM](https://github.com/ml-explore/mlx-lm/blob/main/mlx_lm/SERVER.md) 推理。单独创建推理环境，避免模型依赖进入命令行包。约需下载 4.3 GB 模型权重及额外的依赖。在第一个终端运行以下命令。

```bash
uv venv .local/mlx --python 3.13
uv pip install --python .local/mlx/bin/python mlx-lm==0.32.2 mlx==0.32.5
.local/mlx/bin/python - <<'PY'
from huggingface_hub import snapshot_download
snapshot_download(
    "mlx-community/Qwen2.5-Coder-7B-Instruct-4bit",
    revision="019cc73c45c770444708a6dd8690c66243cc5c80",
    local_dir=".local/models/qwen",
)
PY
mkdir -p .local/hf/hub
HF_HUB_CACHE="$PWD/.local/hf/hub" HF_HUB_OFFLINE=1 .local/mlx/bin/mlx_lm.server \
  --model .local/models/qwen --host 127.0.0.1 --port 18241 --prompt-cache-size 0
```

模型文件 `model.safetensors` 的 SHA-256 应为 `56a3d94706833f753e6c6b47ea57af8ef638cd8cc1d74eca1142ba640b26060e`。

使用 Ollama 或其他 Chat Completions 服务时可跳过 MLX 步骤。设置对应的 `CAUSALHARNESS_BASE_URL`，再将两份 TOML 的 `settings.model` 和 `model_revision` 改成实际加载的模型名称和版本。只运行单题时可使用 `--model`。批量评测以配置文件为准，不读取 `CAUSALHARNESS_MODEL`。如需密钥，通过环境变量 `CAUSALHARNESS_API_KEY` 传入，切勿写入配置或仓库。非本地密钥请求必须使用 HTTPS。题面、生成的代码和公开错误会发送给配置的服务。

## 3. 在另一个终端运行

```bash
export CAUSALHARNESS_BASE_URL=http://127.0.0.1:18241/v1
uv run causalharness run examples/is_sorted.json --model default_model
uv run causalharness eval --config configs/dev.toml --out runs/dev
uv run causalharness eval --config configs/pilot.toml --out runs/pilot
```

每次评测先打印运行目录。网络故障、服务失败或评分中断后，在相同配置下将原运行目录传给 `--resume`。如果已经修改了模型、端点、题目或关键源码，启动一次新运行。

```bash
uv run causalharness eval --config configs/pilot.toml --resume runs/pilot/RUN_ID
```

将 `RUN_ID` 替换为终端显示的目录名。单题退出码 0 表示公开测试通过，1 表示任务未解决，2 表示配置或基础设施失败。批量评测的 0 表示全部评分已完成，即使部分候选未通过。

## 4. 检查产物

| 文件 | 用途 |
| --- | --- |
| `report.html` | 本地打开，筛选修订题、结果分歧和公开测试漏检，查看代码差异 |
| `results.csv` | 每题每策略一行，含代码摘要、状态、成本以及本地追踪路径 |
| `summary.json`、`REPORT.md` | 汇总配对差值、改对与改错计数、成本和延迟 |
| `manifest.json` | 核对提交、题目、模型、运行时和代码指纹 |
| `task-*/frozen.json`、`result.json` | 生成阶段和评分阶段的原子检查点 |
| `task-*/*/trace.jsonl` | 按轮保存本地提示、模型输出、公开反馈、用量和停止原因 |
| `task-*/*/final.py.txt`、`changes.diff` | 最终候选及相对于初稿的变化 |

运行目录包含题目和原始模型输出，默认由 Git 忽略。不要在宿主机上直接执行候选代码。WASI 仅提供隔离的 Python 标准库环境，不支持任意第三方包。这个原型适合本地实验，不提供面向不可信租户的服务级安全保证。

## 5. 不重新调用模型，核对公开结果

```bash
uv run python scripts/verify_report.py
uv run python scripts/verify_report.py --rescore
```

第一条命令对照 HTML、CSV 和 JSON，逐行验证源代码摘要和统计值。第二条还会在新的 WASI 实例中重新运行公开报告里的候选，与参考实现逐题比较。需要已下载的基准和解释器，不需要模型、密钥或私有追踪文件。只复评分数无法证明模型调用的来源，也不能复原历史耗时。
