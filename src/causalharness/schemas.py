"""Typed data at the input, model, sandbox and checkpoint boundaries."""

import keyword
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, field_validator


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Case(Record):
    args: list[JsonValue]
    expected: JsonValue


class Task(Record):
    task_id: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_./-]{0,100}$")
    entry_point: str
    prompt: str = Field(min_length=1, max_length=16_384)
    public_cases: list[Case] = Field(min_length=1, max_length=100)

    @field_validator("entry_point")
    @classmethod
    def identifier(cls, name: str) -> str:
        if not name.isidentifier() or keyword.iskeyword(name):
            raise ValueError("entry_point must be a Python identifier")
        return name


class Strategy(StrEnum):
    DIRECT = "direct"
    RETRY = "retry"
    REPAIR = "repair"


class Settings(Record):
    model: str = Field(min_length=1, max_length=200)
    max_tokens: int = Field(default=512, ge=1, le=4096)
    temperature: float = Field(default=0.0, ge=0, le=2)
    seed: int | None = Field(default=None, ge=0)
    timeout_s: float = Field(default=120, gt=0, le=900)


class Reply(Record):
    text: str
    prompt_tokens: int | None = Field(default=None, ge=0, strict=True)
    completion_tokens: int | None = Field(default=None, ge=0, strict=True)

    @property
    def tokens(self) -> int | None:
        if self.prompt_tokens is None or self.completion_tokens is None:
            return None
        return self.prompt_tokens + self.completion_tokens


class Check(Record):
    status: Literal["passed", "assertion_failed", "runtime_error", "timeout", "sandbox_error"]
    passed: int = 0
    total: int
    feedback: str = ""


class Attempt(Record):
    stage: Literal["draft", "retry", "repair"]
    prompt: str
    reply: Reply | None = None
    code: str | None = None
    check: Check | None = None
    error: Literal["invalid_output", "provider_error"] | None = None
    detail: str = ""
    elapsed_ms: int

    @property
    def status(self) -> str:
        if self.check:
            return self.check.status
        return self.error or "invalid_output"


class Submission(Record):
    """A draft plus at most one optional revision. No grader information."""

    strategy: Strategy
    draft: Attempt
    revision: Attempt | None = None

    @property
    def final(self) -> Attempt:
        return self.revision if self.revision and self.revision.code else self.draft

    @property
    def stop(self) -> str:
        return (self.revision or self.draft).status

    @property
    def tokens(self) -> int | None:
        attempts = [self.draft] + ([self.revision] if self.revision else [])
        total = 0
        for attempt in attempts:
            if not attempt.reply or attempt.reply.tokens is None:
                return None
            total += attempt.reply.tokens
        return total

    @property
    def elapsed_ms(self) -> int:
        return self.draft.elapsed_ms + (self.revision.elapsed_ms if self.revision else 0)
