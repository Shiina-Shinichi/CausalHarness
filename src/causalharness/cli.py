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
from .demo import replay
from .provider import Client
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
            save_submission(out / run_id(), sub, task.task_id, "demo", "fixture")


@app.command()
def setup():
    """Download and verify the pinned CPython WASI runtime."""
    with errors():
        typer.echo(f"Verified {PYTHON.install().name}")


@app.command()
def run(
    task_file: Path,
    strategy: Strategy = Strategy.REPAIR,
    model: Annotated[str, typer.Option(envvar="CAUSALHARNESS_MODEL")] = "qwen2.5-coder:7b",
    out: Path = Path("runs"),
    max_tokens: int = 512,
    timeout: float = 120,
):
    """Solve one JSON task via a compatible model. Only public cases are run."""
    with errors():
        task = Task.model_validate_json(task_file.read_bytes())
        settings = Settings(model=model, max_tokens=max_tokens, timeout_s=timeout)
        provider = client(settings)
        with open_sandbox() as runner:
            agent = Agent(provider, runner)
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
