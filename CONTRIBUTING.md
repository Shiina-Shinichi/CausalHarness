# Contributing to CausalHarness

Start with a small reproducer or a proposed change to [the protocol](docs/PROTOCOL.md). Use a focused branch and link the issue in your pull request.

## Local checks

Use Python 3.11 or newer and uv. Run the following commands from the repository root.

```bash
uv sync --locked
uv run causalharness setup --benchmark
uv run ruff check .
uv run ruff format --check .
uv run pytest -q --cov=causalharness
uv build
```

The setup command downloads a checksum-pinned CPython WASI archive and HumanEval+ dataset. Tests use fixed responses and exercise the actual guest. They do not require model access. With no downloaded assets, integration tests skip locally. CI downloads both before running tests.

## Review criteria

- Keep the model adapter replaceable. Never execute candidate or reference code on the host, including when setup fails.
- Preserve the shared draft, one-revision limit and separation of public feedback from independent scoring. Include a negative test when altering these boundaries.
- Document any change in the task set, prompt, runtime budget or metric. Report results under a new run ID. Do not silently replace a pilot result.
- Give the exact verification command. Do not post raw traces, API keys, private endpoints, private prompts or test data from an employer.
- For a release, verify the default branch, update the package version and release notes, then use the corresponding version tag. The tag workflow rebuilds and tests the wheel before publishing assets to GitHub Releases.
