"""Console entry points. Demo and live modes never fall back to each other."""

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import httpx
import typer
import wasmtime
from pydantic import ValidationError

from .agent import PROMPT_VERSION, Agent
from .assets import PYTHON
from .benchmark import DATASET, Plan, load_items
from .demo import replay
from .experiment import evaluate, identity, initialize
from .provider import Client
from .report import write_report
from .sandbox import open_sandbox
from .schemas import Settings, Strategy, Submission, Task
from .trace import atomic, diff, run_id, save_submission

app = typer.Typer(
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    help="Compare direct generation, a blind retry and a feedback-guided repair.",
)


@contextmanager
def errors() -> Iterator[None]:
    try:
        yield
    except ValidationError as exc:
        fields = [str(e["loc"]) for e in exc.errors(include_input=False)]
        typer.echo(f"Invalid fields: {', '.join(fields)}", err=True)
        raise typer.Exit(2) from None
    except httpx.HTTPError:
        typer.echo("Asset download failed. Check your connection and retry.", err=True)
        raise typer.Exit(2) from None
    except (ValueError, OSError, wasmtime.WasmtimeError) as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(2) from None


def base_url() -> str:
    return os.getenv("CAUSALHARNESS_BASE_URL", "http://127.0.0.1:11434/v1")


def client(settings: Settings) -> Client:
    return Client(settings, base_url(), os.getenv("CAUSALHARNESS_API_KEY", ""))


def show(task: Task, sub: Submission, model: str) -> None:
    typer.echo(f"{model}  /  {task.task_id}  /  {sub.strategy.value}")
    for index, attempt in enumerate((sub.draft, sub.revision), 1):
        if attempt is None:
            continue
        typer.echo(f"\n[{index}] {attempt.stage}  {attempt.status}")
        if index == 2 and diff(sub):
            typer.echo(diff(sub).rstrip())
        if attempt.check:
            check = attempt.check
            typer.echo(f"    public tests  {check.passed}/{check.total}")
            if check.feedback:
                typer.echo("    " + check.feedback)
        elif attempt.detail:
            typer.echo("    " + attempt.detail)
    typer.echo(
        f"\nstop={sub.stop}  selected={sub.final.stage}  calls={1 + int(bool(sub.revision))}"
        f"  tokens={sub.tokens if sub.tokens is not None else 'n/a'}"
    )


@app.command()
def demo(out: Annotated[Path | None, typer.Option(help="Optional replay directory.")] = None):
    """Replay fixed responses and test records offline, without executing code."""
    task, sub = replay()
    typer.echo("OFFLINE REPLAY  |  simulated responses and tool results")
    show(task, sub, "fixture")
    if out is not None:
        with errors():
            uid = run_id()
            save_submission(out / uid, sub, task.task_id, uid, "fixture")
            typer.echo(f"Artifacts: {out / uid}")


@app.command()
def setup(benchmark: bool = False):
    """Download and verify the pinned CPython WASI runtime."""
    with errors():
        typer.echo(f"Verified {PYTHON.install().name}")
        if benchmark:
            typer.echo(f"Verified {DATASET.install().name}")


@app.command()
def run(
    task_file: Path,
    strategy: Strategy = Strategy.REPAIR,
    model: Annotated[str, typer.Option(envvar="CAUSALHARNESS_MODEL")] = "qwen2.5-coder:7b",
    out: Path = Path("runs"),
    max_tokens: int = 512,
    timeout: float = 120,
    rewrite: Annotated[
        bool, typer.Option("--rewrite", help="Request a different algorithm on revision.")
    ] = False,
):
    """Solve one JSON task via a compatible model. Only public cases are run."""
    with errors():
        task = Task.model_validate_json(task_file.read_bytes())
        settings = Settings(model=model, max_tokens=max_tokens, timeout_s=timeout)
        provider = client(settings)
        with open_sandbox() as runner:
            agent = Agent(provider, runner, rewrite=rewrite)
            sub = agent.submit(task, strategy, agent.attempt(task))
        uid = run_id()
        target = out / uid
        save_submission(target, sub, task.task_id, uid, model)
        atomic(
            target / "config.json",
            json.dumps(
                {
                    "settings": settings.model_dump(),
                    "prompt_version": PROMPT_VERSION,
                    "runtime": PYTHON.sha256,
                    "strategy": strategy,
                    "rewrite": rewrite,
                },
                indent=2,
            ),
        )
        show(task, sub, model)
        typer.echo(f"Artifacts: {target}")
        if sub.stop in {"provider_error", "sandbox_error"}:
            raise typer.Exit(2)
        if sub.stop != "passed":
            raise typer.Exit(1)


@app.command("eval")
def evaluate_command(
    config: Annotated[Path, typer.Option(help="TOML next to public.json")],
    out: Path = Path("runs"),
    resume: Annotated[Path | None, typer.Option(help="Existing run directory")] = None,
):
    """Freeze three strategies per task, then grade them on separate inputs."""
    with errors():
        plan = Plan.load(config)
        items = load_items(plan, config.with_name("public.json"))
        provider = client(plan.settings)
        with open_sandbox() as runner:
            root, manifest = initialize(out, identity(plan, items, base_url()), resume)
            typer.echo(f"Run: {root}")
            results = evaluate(
                Agent(provider, runner, rewrite=plan.rewrite),
                runner,
                items,
                root,
                manifest,
                typer.echo,
            )
            summary = write_report(root, results, manifest)
        typer.echo(f"Report: {root / 'REPORT.md'}")
        if not summary["complete"]:
            typer.echo(
                "Incomplete run. Correct the infrastructure failure, then use --resume.", err=True
            )
            raise typer.Exit(2)
        for key, arm in summary["arms"].items():
            typer.echo(f"  {key:<8} {arm['passed']}/{summary['tasks']}")
        typer.echo(f"repair vs retry: {summary['repair_vs_retry']['delta_pp']:+.2f} pp")


@app.command()
def mcp():
    """Start the WASI Python verification MCP server over stdio."""
    from .mcp_server import serve

    serve()
