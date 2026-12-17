# CausalHarness

[![CI](https://github.com/Shiina-Shinichi/CausalHarness/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Shiina-Shinichi/CausalHarness/actions/workflows/ci.yml)
[中文](README.md) · [Pilot Report](reports/pilot/REPORT.md) · [Reproduction](docs/REPRODUCE.md) · [Architecture & Acceptance](PROJECT_BLUEPRINT.md)

**A bounded Python coding agent and paired evaluation harness for comparing test feedback strategies.** When an initial draft fails public tests, how many extra tasks does concrete failure detail solve compared with simply telling the model that tests failed?

Starting from the exact same first draft on every task, CausalHarness compares `Direct` submission, blind `Retry`, and feedback-guided `Repair` inside capability-limited CPython WASI sandboxes, then grades frozen submissions on held-out HumanEval+ inputs.

![Offline deterministic replay: fixing strict inequality to non-decreasing comparison moves public checks from 2/3 to 3/3.](docs/demo.gif)

## Empirical Findings

### 1. Pre-specified 30-Task Pilot

`Qwen2.5-Coder-7B-Instruct` 4-bit (MLX LM 0.32.2) · 30 pinned HumanEval+ tasks · 26,722 independent grading inputs

| Strategy | After Public Failure | Solved | Mean Tokens / Task | P95 Latency |
| --- | --- | ---: | ---: | ---: |
| Direct | Submit original draft | 18/30 | 307.70 | 8.38 s |
| Retry | Notify failure only, 1 revision | 18/30 | 395.80 | 10.32 s |
| Repair | Add first failing input & expected/actual or exception | 18/30 | 403.63 | 10.39 s |

**All three strategies solved the exact same 18 tasks (0.0 pp difference).** Eight drafts failed public checks and triggered revision; in `Repair`, **8/8 extracted revisions were identical to the initial draft** (7/8 in `Retry`). Three additional drafts passed public checks but failed independent grading, and one hit the 512-token output cap.

### 2. Requesting a Different Algorithm (`--rewrite`) & Held-Out 2×2 Validation

Appending an explicit algorithm-replacement instruction (`--rewrite`) to those 8 failed pilot drafts changed 7/8 drafts in each arm (previously 1/8 for Retry and 0/8 for Repair) and solved `4/8` (`Retry`) and `3/8` (`Repair`) on full independent grading ([exploration details](docs/REWRITE.md)).

On **30 held-out tasks** excluded from both dev and pilot splits ([validation details](docs/VALIDATION.md)):
- Shared `Direct` baseline, original `Retry`, and original `Repair` all stayed at **26/30** (`0/4` failed drafts fixed).
- Explicit algorithm rewrite (`--rewrite`) reached **28/30** with `Retry` (`2/4` fixed) and **27/30** with `Repair` (`1/4` fixed).

Only four held-out tasks triggered a revision. These observations on one model and hand-picked tasks cannot establish a general advantage for detailed feedback or explain why the model repeated code.

[Interactive HTML Report](https://github.com/Shiina-Shinichi/CausalHarness/releases/download/v0.1.0/report.html) · [Pilot CSV](reports/pilot/results.csv) · [Dev Case Study](docs/CASE_STUDY.md) · [Validation CSV](reports/validation/results.csv)

## Quick Start

Requires Python 3.11+ on macOS or Linux. The offline replay uses fixed fixtures without calling a model or executing untrusted code on the host.

```bash
git clone https://github.com/Shiina-Shinichi/CausalHarness.git
cd CausalHarness
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
causalharness demo
```

### Run Against a Live OpenAI-Compatible Endpoint

```bash
causalharness setup
causalharness run examples/is_sorted.json --model qwen2.5-coder:7b --strategy repair --rewrite
```

`setup` downloads and SHA-256 verifies a pinned CPython WASI runtime. Each execution runs inside a fresh Wasmtime `Store` with read-only stdlib, no host project mount, no network or inherited environment, a 128 MiB memory cap, 12B fuel cap, 4s wall-clock timeout, and 2 MB output cap.

### Use as an MCP Sandbox Plugin in AI Coding Assistants

After running `causalharness setup`, you can expose the capability-limited WASI verifier (`wasi_verify_python`) and differential tester (`wasi_compare_implementations`) over MCP stdio via `causalharness mcp`. See the [.agents/plugins/causalharness-wasi](.agents/plugins/causalharness-wasi/README.md) plugin configuration for Antigravity. Run `python examples/mcp_demo.py` for a live stdio example.  Cursor, Claude Code, and global MCP configs can invoke `causalharness mcp` directly.

### Model-Free Verification & Re-Scoring

```bash
causalharness setup --benchmark
python scripts/verify_report.py --rescore
```

Reconciles code digests, CSV rows, embedded HTML payloads, and summary statistics across published reports, then re-executes all valid submissions against reference solutions inside fresh WASI instances without any model or API key.

## Code Tour

- [agent.py](src/causalharness/agent.py): Bounded two-step controller and `--rewrite` prompt construction.
- [sandbox.py](src/causalharness/sandbox.py): Capability-limited Wasmtime WASI executor; expected outputs remain on the host.
- [experiment.py](src/causalharness/experiment.py): Shared-draft generation, candidate freezing, atomic checkpoint resume, and isolated grading.
- [report.py](src/causalharness/report.py) & [dashboard.py](src/causalharness/dashboard.py): Paired statistics and self-contained offline diff viewer.
- [mcp_server.py](src/causalharness/mcp_server.py): Stdio MCP server with WASI verification, differential testing, and duplicate blocking and AST similarity alerts.
