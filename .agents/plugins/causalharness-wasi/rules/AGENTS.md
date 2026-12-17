# CausalHarness WASI Verification Rules

1. **Prefer WASI Sandbox for Pure Python Functions**: When verifying, debugging, or edge-case testing standalone Python standard-library functions, call `wasi_verify_python` instead of running `python -c` on the host. Each call runs inside a fresh Wasmtime instance (`128 MiB` RAM, `12B` fuel, `4 s` timeout, no host filesystem or network).
2. **Honor Anti-Anchoring Circuit Breakers**: If `wasi_verify_python` reports `circuit_breaker: "ANCHORED_REVISION"` (`exact_duplicate` or `cosmetic_only`), do NOT submit another minor line tweak. Re-read the specification and replace the underlying algorithm.
3. **Use Differential WASI Checks for Refactors**: When optimizing or rewriting an existing standard-library Python function, call `wasi_compare_implementations` across normal and boundary inputs to check agreement on the supplied inputs (`equivalent: true`) and confirm `ast_changed: true`.
