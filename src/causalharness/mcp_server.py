"""Stdio MCP server exposing the capability-limited WASI sandbox and anti-anchoring checks."""

import ast
import doctest
import json
import os
import sys
import threading
from contextlib import ExitStack
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import BinaryIO

from .agent import REWRITE_INSTRUCTION, extract
from .assets import PYTHON
from .sandbox import Case, ExecutionError, Sandbox, equivalent, failure, open_sandbox
from .trace import digest

PROTOCOL_DEFAULT = "2024-11-05"

TOOLS = [
    {
        "name": "wasi_verify_python",
        "description": (
            "Execute a Python pure-function module inside a fresh capability-limited CPython WASI "
            "sandbox (128 MiB RAM, 12B fuel, 4s timeout, read-only stdlib, no host filesystem or "
            "network). Checks test cases, literal doctests, or exploratory inputs, and detects "
            "exact or AST-equivalent anchored revisions."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "Runnable Python module (stdlib only) or fenced code block defining entry_point.",
                },
                "entry_point": {
                    "type": "string",
                    "description": "Top-level function name to invoke.",
                },
                "cases": {
                    "type": "array",
                    "description": "Explicit input/expected test cases using JSON value semantics.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "args": {"type": "array", "description": "Positional arguments list."},
                            "expected": {"description": "Expected JSON-compatible return value."},
                        },
                        "required": ["args", "expected"],
                    },
                },
                "inputs": {
                    "type": "array",
                    "description": "Optional positional-argument lists to execute and inspect actual outputs.",
                    "items": {"type": "array"},
                },
                "include_doctests": {
                    "type": "boolean",
                    "description": "Extract literal >>> entry_point(...) doctest cases via AST without host eval.",
                    "default": True,
                },
                "previous_code": {
                    "type": "string",
                    "description": "Optional previous failed draft to check for exact or AST-equivalent anchoring.",
                },
                "session_key": {
                    "type": "string",
                    "description": "Optional task identifier for tracking repeated attempts in this session.",
                },
            },
            "required": ["code", "entry_point"],
        },
    },
    {
        "name": "wasi_compare_implementations",
        "description": (
            "Differential testing in two fresh WASI sandboxes: run reference_code and candidate_code "
            "on the same batch of inputs, verify whether the AST actually changed, and report batch "
            "equivalence or the first counterexample."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reference_code": {
                    "type": "string",
                    "description": "Reference Python module defining entry_point.",
                },
                "candidate_code": {
                    "type": "string",
                    "description": "Candidate or rewritten Python module defining entry_point.",
                },
                "entry_point": {
                    "type": "string",
                    "description": "Top-level function name present in both modules.",
                },
                "inputs": {
                    "type": "array",
                    "description": "Batch of positional-argument lists, e.g. [[[1, 2, 1]], [[]]].",
                    "items": {"type": "array"},
                },
            },
            "required": ["reference_code", "candidate_code", "entry_point", "inputs"],
        },
    },
]


def _pkg_version() -> str:
    try:
        return version("causalharness")
    except PackageNotFoundError:
        return "0.1.0"


def _strip_docstrings(node: ast.AST) -> None:
    for child in ast.walk(node):
        if isinstance(child, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = child.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                if len(body) == 1 and not isinstance(child, ast.Module):
                    body[0] = ast.Pass()
                else:
                    body.pop(0)


def ast_digest(source: str) -> str | None:
    """Normalized AST SHA-256 ignoring formatting, comments, and docstrings."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return None
    _strip_docstrings(tree)
    return digest(ast.unparse(tree))


def extract_doctests(source: str, entry: str) -> list[Case]:
    """Parse literal >>> entry(...) doctest examples strictly via AST (never executes host code)."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return []
    docs: list[str] = []
    if mod_doc := ast.get_docstring(tree, clean=False):
        docs.append(mod_doc)
    for node in tree.body:
        if (
            isinstance(node, ast.FunctionDef)
            and node.name == entry
            and (fn_doc := ast.get_docstring(node, clean=False))
        ):
            docs.append(fn_doc)
    parser = doctest.DocTestParser()
    cases: list[Case] = []
    for doc in docs:
        for ex in parser.get_examples(doc):
            want_raw = ex.want.strip()
            if not want_raw:
                continue
            try:
                expr = ast.parse(ex.source.strip(), mode="eval").body
                if (
                    not isinstance(expr, ast.Call)
                    or not isinstance(expr.func, ast.Name)
                    or expr.func.id != entry
                    or expr.keywords
                    or any(isinstance(a, ast.Starred) for a in expr.args)
                ):
                    continue
                args = [ast.literal_eval(a) for a in expr.args]
                expected = ast.literal_eval(want_raw)
            except (SyntaxError, ValueError, TypeError, MemoryError, RecursionError):
                continue
            if expected is not None or want_raw == "None":
                cases.append(Case(args=args, expected=expected))
    return cases


def _ensure_local_cache_fallback() -> None:
    if os.getenv("CAUSALHARNESS_CACHE") or PYTHON.path.is_file():
        return
    repo_cache = Path(__file__).resolve().parents[2] / ".local" / "cache"
    if (repo_cache / PYTHON.name).is_file():
        os.environ["CAUSALHARNESS_CACHE"] = str(repo_cache)


class WasiVerifierService:
    """Stateful WASI verification service with compiled-module reuse and anchoring detection."""

    def __init__(self) -> None:
        self._stack = ExitStack()
        self._sandbox: Sandbox | None = None
        self._lock = threading.Lock()
        self._history: dict[str, tuple[str, str]] = {}

    def close(self) -> None:
        with self._lock:
            self._sandbox = None
            self._stack.close()

    def _runner(self) -> Sandbox:
        if self._sandbox is None:
            _ensure_local_cache_fallback()
            self._sandbox = self._stack.enter_context(open_sandbox())
        return self._sandbox

    def verify(self, arguments: dict) -> dict:
        raw_code = str(arguments.get("code", ""))
        entry = str(arguments.get("entry_point", "")).strip()
        if not entry:
            raise ValueError("entry_point is required")
        source = extract(raw_code, entry)
        if not source:
            return {
                "status": "invalid_output",
                "detail": f"Could not parse a valid Python module with top-level def {entry}(...).",
            }

        code_sha = digest(source)
        norm_sha = ast_digest(source) or code_sha
        raw_cases = arguments.get("cases") or []
        cases = [Case.model_validate(c) for c in raw_cases]
        doctest_count = 0
        if arguments.get("include_doctests", True):
            extracted = extract_doctests(source, entry)
            existing_args = [c.args for c in cases]
            for c in extracted:
                if c.args not in existing_args:
                    cases.append(c)
                    doctest_count += 1

        raw_inputs = arguments.get("inputs") or []
        if not isinstance(raw_inputs, list) or any(not isinstance(i, list) for i in raw_inputs):
            raise ValueError("inputs must be a list of positional-argument lists")
        if not cases and not raw_inputs:
            raise ValueError(
                "Provide at least one item in 'cases', 'inputs', or a literal >>> doctest."
            )

        key = digest(
            json.dumps(
                [
                    arguments.get("session_key"),
                    entry,
                    [case.model_dump() for case in cases],
                    raw_inputs,
                ],
                sort_keys=True,
            )
        )
        prev_code_sha = prev_ast_sha = None
        if prev_raw := arguments.get("previous_code"):
            prev_src = extract(str(prev_raw), entry) or str(prev_raw)
            prev_code_sha = digest(prev_src)
            prev_ast_sha = ast_digest(prev_src) or prev_code_sha

        out: dict = {
            "entry_point": entry,
            "code_sha256": code_sha,
            "ast_sha256": norm_sha,
            "doctests_extracted": doctest_count,
        }

        with self._lock:
            previous = self._history.get(key)
            if previous and previous[0] == code_sha:
                return {
                    **out,
                    "status": "duplicate_blocked",
                    "executed": False,
                    "unchanged_from_previous": "exact_duplicate",
                    "circuit_breaker": "ANCHORED_REVISION",
                    "rewrite_instruction": REWRITE_INSTRUCTION,
                }
            if previous and prev_code_sha is None:
                prev_code_sha, prev_ast_sha = previous
            runner = self._runner()
            if cases:
                chk = runner.check(source, entry, cases)
                out.update(
                    {
                        "status": chk.status,
                        "passed": chk.passed,
                        "total": chk.total,
                        "first_failure": chk.feedback,
                    }
                )
            if raw_inputs:
                try:
                    rows = runner.execute(source, entry, raw_inputs)
                    out["input_outputs"] = [
                        {"args": inp, **row} for inp, row in zip(raw_inputs, rows, strict=True)
                    ]
                    if not cases:
                        has_err = any("error" in r for r in rows)
                        out["status"] = "runtime_error" if has_err else "executed"
                except ExecutionError as exc:
                    out["input_error"] = {"status": exc.status, "detail": str(exc)}
                    if not cases:
                        out["status"] = exc.status

            status = out["status"]
            if cases and status in {"assertion_failed", "runtime_error"}:
                if key not in self._history and len(self._history) >= 128:
                    self._history.pop(next(iter(self._history)))
                self._history[key] = (code_sha, norm_sha)
            else:
                self._history.pop(key, None)

        if status not in {"passed", "executed"} and prev_code_sha is not None:
            if code_sha == prev_code_sha:
                out["unchanged_from_previous"] = "exact_duplicate"
            elif norm_sha == prev_ast_sha:
                out["unchanged_from_previous"] = "cosmetic_only"
            if "unchanged_from_previous" in out:
                out["circuit_breaker"] = "ANCHORED_REVISION"
                out["rewrite_instruction"] = REWRITE_INSTRUCTION

        return out

    def compare(self, arguments: dict) -> dict:
        entry = str(arguments.get("entry_point", "")).strip()
        if not entry:
            raise ValueError("entry_point is required")
        ref_src = extract(str(arguments.get("reference_code", "")), entry)
        cand_src = extract(str(arguments.get("candidate_code", "")), entry)
        if not ref_src or not cand_src:
            return {
                "equivalent": False,
                "status": "invalid_output",
                "detail": f"Both reference_code and candidate_code must define top-level def {entry}(...).",
            }
        inputs = arguments.get("inputs")
        if (
            not isinstance(inputs, list)
            or not inputs
            or any(not isinstance(i, list) for i in inputs)
        ):
            raise ValueError("inputs must be a non-empty list of positional-argument lists")

        ref_ast = ast_digest(ref_src)
        cand_ast = ast_digest(cand_src)

        with self._lock:
            runner = self._runner()
            try:
                ref_rows = runner.execute(ref_src, entry, inputs)
            except ExecutionError as exc:
                return {
                    "equivalent": False,
                    "status": f"reference_{exc.status}",
                    "detail": str(exc),
                }
            try:
                cand_rows = runner.execute(cand_src, entry, inputs)
            except ExecutionError as exc:
                return {
                    "equivalent": False,
                    "status": exc.status,
                    "passed": 0,
                    "total": len(inputs),
                    "ast_changed": ref_ast != cand_ast,
                    "first_mismatch": str(exc),
                }

        passed = 0
        mismatch = ""
        status = "passed"
        for args, ref_row, cand_row in zip(inputs, ref_rows, cand_rows, strict=True):
            same_val = (
                "value" in ref_row
                and "value" in cand_row
                and equivalent(cand_row["value"], ref_row["value"])
            )
            same_err = (
                "error" in ref_row and "error" in cand_row and ref_row["error"] == cand_row["error"]
            )
            if same_val or same_err:
                passed += 1
            elif not mismatch:
                status = "runtime_error" if "error" in cand_row else "assertion_failed"
                exp = ref_row.get("value", f"<raises {ref_row.get('error')}>")
                act = cand_row.get("error", cand_row.get("value"))
                label = "exception" if "error" in cand_row else "actual"
                mismatch = failure(Case(args=args, expected=exp), act, label)

        return {
            "scope": "provided_inputs_only",
            "matching_exceptions": sum(
                "error" in a and a == b for a, b in zip(ref_rows, cand_rows, strict=True)
            ),
            "equivalent": passed == len(inputs),
            "status": status,
            "passed": passed,
            "total": len(inputs),
            "ast_changed": ref_ast != cand_ast,
            "first_mismatch": mismatch,
            "reference_sha256": digest(ref_src),
            "candidate_sha256": digest(cand_src),
        }


def handle_rpc(service: WasiVerifierService, message: dict) -> dict | None:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return {
            "jsonrpc": "2.0",
            "id": message.get("id") if isinstance(message, dict) else None,
            "error": {"code": -32600, "message": "Invalid Request"},
        }

    method = message.get("method")
    msg_id = message.get("id")
    params = message.get("params") or {}

    if "id" not in message:
        return None

    if method == "initialize":
        proto = params.get("protocolVersion") if isinstance(params, dict) else None
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": proto or PROTOCOL_DEFAULT,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "causalharness-wasi", "version": _pkg_version()},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = params.get("name") if isinstance(params, dict) else None
        args = (params.get("arguments") if isinstance(params, dict) else None) or {}
        if not isinstance(args, dict):
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": "Tool arguments must be an object"},
            }
        try:
            if name == "wasi_verify_python":
                payload = service.verify(args)
            elif name == "wasi_compare_implementations":
                payload = service.compare(args)
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32602, "message": f"Unknown tool: {name}"},
                }
            is_err = payload.get("status") in {"invalid_output", "sandbox_error"}
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
                    "isError": is_err,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)})}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def _read_message(stream: BinaryIO) -> tuple[bytes, bool] | None:
    """Read either newline-delimited JSON-RPC (MCP stdio) or Content-Length framed JSON-RPC."""
    while True:
        line = stream.readline()
        if not line:
            return None
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith(b"content-length:"):
            length = int(stripped.split(b":", 1)[1].strip())
            while True:
                hdr = stream.readline()
                if not hdr or not hdr.strip():
                    break
            body = stream.read(length)
            return (body, True) if body else None
        return (stripped, False)


def _write_message(stream: BinaryIO, payload: dict, framed: bool) -> None:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framed:
        stream.write(f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii") + raw)
    else:
        stream.write(raw + b"\n")
    stream.flush()


def serve(stdin: BinaryIO | None = None, stdout: BinaryIO | None = None) -> None:
    inp = stdin or sys.stdin.buffer
    out = stdout or sys.stdout.buffer
    service = WasiVerifierService()
    try:
        while item := _read_message(inp):
            raw, framed = item
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                _write_message(
                    out,
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": "Parse error"},
                    },
                    framed,
                )
                continue
            reply = handle_rpc(service, msg)
            if reply is not None:
                _write_message(out, reply, framed)
    finally:
        service.close()


if __name__ == "__main__":
    serve()
