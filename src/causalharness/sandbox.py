"""Execute one batch of inputs in a fresh, capability-limited WASI instance."""

import io
import json
import tempfile
import threading
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path

import wasmtime as wasm

from .assets import PYTHON
from .schemas import Case, Check

OUTPUT_LIMIT = 2_000_000
MEMORY_BYTES = 128 * 1024 * 1024
FUEL = 12_000_000_000
GUEST = files("causalharness").joinpath("guest.py").read_text(encoding="utf-8")


class ExecutionError(Exception):
    def __init__(self, status: str, detail: str):
        self.status = status
        super().__init__(detail)


@contextmanager
def open_sandbox() -> Iterator["Sandbox"]:
    # Materialize verified stdlib files in a private directory, never a project mount.
    with tempfile.TemporaryDirectory(prefix="ch-wasi-") as tmp:
        with zipfile.ZipFile(io.BytesIO(PYTHON.read())) as archive:
            archive.extractall(tmp, members=[p for p in archive.namelist() if p.startswith("lib/")])
            binary = archive.read("python.wasm")
        yield Sandbox(binary, Path(tmp) / "lib")


class Sandbox:
    """Single-consumer engine. Only immutable bytecode is reused between calls."""

    def __init__(self, binary: bytes, lib: Path, timeout: float = 4.0):
        cfg = wasm.Config()
        cfg.consume_fuel = True
        cfg.epoch_interruption = True
        self.engine = wasm.Engine(cfg)
        self.module = wasm.Module(self.engine, binary)
        self.linker = wasm.Linker(self.engine)
        self.linker.define_wasi()
        self.lib = lib
        self.timeout = timeout

    def execute(self, source: str, entry: str, inputs: list[list]) -> list[dict]:
        payload = json.dumps([source, entry, inputs], allow_nan=False)
        if len(payload) > 2_000_000:
            raise ExecutionError("sandbox_error", "input batch too large")
        output = bytearray()

        def capture(chunk: bytes) -> int:
            output.extend(chunk[: OUTPUT_LIMIT + 1 - len(output)])
            return len(chunk)

        with wasm.Store(self.engine) as store:
            wasi = wasm.WasiConfig()
            wasi.argv = ["python", "-B", "-S", "-c", GUEST, payload]
            wasi.env = [("PYTHONHOME", "/runtime"), ("PYTHONHASHSEED", "0")]
            wasi.preopen_dir(str(self.lib), "/runtime/lib", fs_mutable=False)
            wasi.stdout_custom = capture
            store.set_wasi(wasi)
            store.set_limits(memory_size=MEMORY_BYTES, instances=1, memories=1)
            store.set_fuel(FUEL)
            store.set_epoch_deadline(1)
            timer = threading.Timer(self.timeout, self.engine.increment_epoch)
            timer.start()
            try:
                instance = self.linker.instantiate(store, self.module)
                instance.exports(store)["_start"](store)
            except wasm.Trap as exc:
                if exc.trap_code in (wasm.TrapCode.OUT_OF_FUEL, wasm.TrapCode.INTERRUPT):
                    raise ExecutionError("timeout", "WASI execution budget exceeded") from None
                raise ExecutionError("runtime_error", "WASI trap") from None
            except wasm.ExitTrap as exc:
                raise ExecutionError("runtime_error", f"guest exited ({exc.code})") from None
            except wasm.WasmtimeError:
                raise ExecutionError("sandbox_error", "WASI engine failure") from None
            finally:
                timer.cancel()
                timer.join()

        if len(output) > OUTPUT_LIMIT:
            raise ExecutionError("runtime_error", "output limit exceeded")
        try:
            rows = json.loads(output)
            if (
                not isinstance(rows, list)
                or len(rows) != len(inputs)
                or not all(
                    isinstance(r, dict) and (set(r) == {"value"} or set(r) == {"error"})
                    for r in rows
                )
            ):
                raise ValueError
            return rows
        except (ValueError, RecursionError):
            raise ExecutionError("runtime_error", "invalid guest output") from None

    def check(self, source: str, entry: str, cases: list[Case]) -> Check:
        try:
            rows = self.execute(source, entry, [case.args for case in cases])
        except ExecutionError as exc:
            return Check(status=exc.status, total=len(cases), feedback=str(exc))
        passed = 0
        status = "passed"
        detail = ""
        for case, row in zip(cases, rows, strict=True):
            if "value" in row and equivalent(row["value"], case.expected):
                passed += 1
            elif not detail:
                status = "runtime_error" if "error" in row else "assertion_failed"
                actual = row.get("error", row.get("value"))
                detail = failure(case, actual, "exception" if "error" in row else "actual")
        return Check(status=status, passed=passed, total=len(cases), feedback=detail)


def failure(case: Case, actual: object, label: str = "actual") -> str:
    def short(value: object) -> str:
        return json.dumps(value, ensure_ascii=True)[:240]

    return f"args={short(case.args)} expected={short(case.expected)} {label}={short(actual)}"


def equivalent(actual: object, expected: object) -> bool:
    """JSON semantics, including boolean vs number and ordered arrays."""
    if isinstance(expected, bool) or isinstance(actual, bool):
        return actual is expected
    if isinstance(expected, list) and isinstance(actual, list):
        return len(expected) == len(actual) and all(
            equivalent(a, b) for a, b in zip(actual, expected, strict=True)
        )
    if isinstance(expected, dict) and isinstance(actual, dict):
        return actual.keys() == expected.keys() and all(
            equivalent(actual[k], v) for k, v in expected.items()
        )
    return actual == expected
