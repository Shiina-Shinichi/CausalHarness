# CausalHarness WASI Verifier Plugin

Packages CausalHarness's capability-limited CPython WASI sandbox (`128 MiB` RAM, `12B` fuel, `4 s` timeout, zero host filesystem/network access) and AST anti-anchoring guard as an MCP plugin for AI coding assistants.

## Prerequisites

Install CausalHarness and download the checksum-pinned CPython WASI runtime once:

```bash
pip install .
causalharness setup
```

## Usage in Antigravity

Check the workspace MCP tool list for both tools below. To install it globally across all workspaces, copy this folder into `~/.gemini/config/plugins/causalharness-wasi` or add `causalharness mcp` to your MCP config.

## Usage in Cursor / Claude Code / Standard MCP Clients

Add the stdio server to your `mcp_config.json` (or `.mcp.json`):

```json
{
  "mcpServers": {
    "causalharness-wasi": {
      "command": "causalharness",
      "args": ["mcp"]
    }
  }
}
```

## Exposed MCP Tools

- `wasi_verify_python`: Execute a Python function against `cases`, literal `>>>` doctests, or exploratory `inputs` in a fresh WASI store, with `ANCHORED_REVISION` circuit-breaker alerts when a failed revision repeats the previous AST.
- `wasi_compare_implementations`: Run `reference_code` and `candidate_code` in isolated WASI stores on the same `inputs` to verify behavioral equivalence and AST change.

## Reproduce a repair session

From the repository root, run `python examples/mcp_demo.py` after setup. The client sends a fixed draft, repeats it, then checks a corrected function using the real stdio server.

```text
Tools: wasi_verify_python, wasi_compare_implementations
assertion_failed args=[[1, 1, 2]] expected=true actual=false
duplicate_blocked ANCHORED_REVISION
passed 2/2
passed 4/4
```

An exact repeat of the last failed extracted source for the same session key, function, cases and inputs returns `duplicate_blocked` without execution. A cosmetic edit runs again and can produce a similarity alert on failure. Use a distinct `session_key` per task. The server remembers up to 128 failed checks in memory. Exploratory inputs alone never create a failed-check record. Differential agreement includes matching exception types and only covers the supplied inputs. Check `matching_exceptions` before interpreting the result.
