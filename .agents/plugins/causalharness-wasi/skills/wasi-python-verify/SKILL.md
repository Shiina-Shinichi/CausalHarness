---
name: wasi-python-verify
description: Verify, debug, and differentially test Python pure functions inside CausalHarness's zero-trust CPython WASI sandbox with AST anti-anchoring detection.
---

# WASI Python Verification & Anti-Anchoring Workflow

## Tools Provided

- `wasi_verify_python`: Runs a Python module in a fresh CPython 3.15 WASI store (`128 MiB` memory, `12B` fuel, `4 s` timeout, read-only stdlib, zero host/network access). Supports explicit `cases` (`{args, expected}`), literal `>>>` docstring doctests (`include_doctests: true`, parsed strictly via `ast.literal_eval`), and exploratory `inputs`.
- `wasi_compare_implementations`: Runs `reference_code` and `candidate_code` in separate fresh WASI stores on a shared `inputs` batch, reporting behavioral equivalence, first counterexample, and `ast_changed`.

## Recommended Workflow

1. **Initial Verification**: Pass the module `code`, `entry_point`, and boundary `cases` (or `>>>` doctests) to `wasi_verify_python`.
2. **Repairing Failures Without Self-Anchoring**:
   - In the 30-task pilot, all eight feedback-guided revisions repeated their extracted draft code.
   - If a check fails, inspect which requirement the algorithm violates. If `circuit_breaker: "ANCHORED_REVISION"` triggers, discard the draft's approach and design a fresh algorithm from the specification.
3. **Safe Performance Refactoring**: Keep the clear brute-force version as `reference_code`, write the optimized version as `candidate_code`, and pass diverse edge-case `inputs` to `wasi_compare_implementations`.
