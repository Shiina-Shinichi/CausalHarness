# CausalHarness v0.1.0

Initial public release of **CausalHarness**, a bounded Python coding agent, WASI sandbox runner, and paired evaluation harness for comparing test feedback strategies.

## Highlights

- **Capability-Limited WASI Execution**: Runs every candidate in a fresh Wasmtime instance using checksum-pinned CPython 3.15.2 WASI (`128 MiB` linear memory, `12B` fuel budget, `4 s` wall-clock timeout, `2 MB` stdout limit, read-only standard library, and host-side expected-value comparison).
- **Shared-Draft Paired Evaluation**: Freezes `Direct`, blind `Retry`, and feedback-guided `Repair` submissions from the same initial draft before running independent HumanEval+ v0.1.10 grading, with atomic `--resume` checkpoints and self-contained HTML diff dashboards.
- **Empirical Findings Across 70 Distinct Tasks**:
  - **10-task dev split**: `Direct` 9/10, `Retry` 9/10, `Repair` 10/10 (`HumanEval/26` repaired for +56 tokens).
  - **30-task pre-specified pilot** (`26,722` independent inputs): `Direct`, `Retry`, and `Repair` all solved the exact same `18/30` tasks (`0.0 pp` difference, `+31.2%` token overhead for `Repair`), diagnosing `8/8` unchanged `Repair` revisions and `3` public-test false positives.
  - **Post-hoc rewrite study & 30-task held-out 2×2 validation**: Adding an explicit algorithm-replacement instruction (`--rewrite`) changed 7/8 drafts per arm in the exploratory subset (4 fixes with Retry and 3 with Repair). On the separate validation split, observed scores ranged from `26/30` (original prompts) to `28/30` (`Rewrite + Retry`) and `27/30` (`Rewrite + Repair`). Only four held-out drafts needed revision. This small sample does not establish a general benefit of feedback.
- **Model-Free Auditability**: `python scripts/verify_report.py --rescore` verifies hashes, CSVs, and HTML payloads and re-scores valid pilot, exploration and validation submissions in fresh WASI sandboxes without a model.
- **MCP Sandbox Verifier Plugin**: `causalharness mcp` (bundled for workspace auto-discovery under `.agents/plugins/causalharness-wasi`) exposes `wasi_verify_python` and `wasi_compare_implementations` with repeated failure blocking and AST similarity alerts to AI coding assistants.

## Release Assets

- `causalharness-0.1.0-py3-none-any.whl` & `causalharness-0.1.0.tar.gz`: Installable Python package (`pip install causalharness-0.1.0-py3-none-any.whl`).
- `report.html` & `results.csv`: Offline interactive diff viewer and per-task paired records for the 30-task pilot.
- `walkthrough.mp4`: Terminal and report walkthrough.
- `SHA256SUMS`: Verify downloaded assets via `sha256sum -c SHA256SUMS`.
