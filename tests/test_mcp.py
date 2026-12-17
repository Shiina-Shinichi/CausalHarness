import io
import json
import subprocess
from pathlib import Path

import pytest

from causalharness.assets import PYTHON
from causalharness.mcp_server import (
    WasiVerifierService,
    ast_digest,
    extract_doctests,
    serve,
)

requires_wasi = pytest.mark.skipif(
    not PYTHON.path.is_file(),
    reason="run causalharness setup for WASI MCP integration tests",
)


def test_ast_digest_ignores_formatting_and_docstrings():
    v1 = 'def add(a, b):\n    """Doc 1."""\n    # comment\n    return a + b\n'
    v2 = "def add(a,b):\n    return (a + b)\n"
    v3 = "def add(a, b):\n    return a - b\n"
    assert ast_digest(v1) == ast_digest(v2)
    assert ast_digest(v1) != ast_digest(v3)


def test_extract_doctests_never_evaluates_arbitrary_code():
    code = '''
def is_sorted(xs):
    """
    >>> is_sorted([1, 2, 2])
    True
    >>> is_sorted([3, 1])
    False
    >>> __import__("os").system("echo unsafe")
    0
    """
    return xs == sorted(xs)
'''
    cases = extract_doctests(code, "is_sorted")
    assert len(cases) == 2
    assert cases[0].args == [[1, 2, 2]] and cases[0].expected is True
    assert cases[1].args == [[3, 1]] and cases[1].expected is False


@requires_wasi
def test_mcp_stdio_roundtrip_and_anchoring_circuit_breaker():
    requests = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05"},
        },
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "wasi_verify_python",
                "arguments": {
                    "entry_point": "is_sorted",
                    "code": (
                        "def is_sorted(xs):\n"
                        '    """>>> is_sorted([1, 1, 2])\n    True\n    """\n'
                        "    return all(a < b for a, b in zip(xs, xs[1:]))\n"
                    ),
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "wasi_verify_python",
                "arguments": {
                    "entry_point": "is_sorted",
                    "code": (
                        "def is_sorted(xs):\n"
                        "    # Cosmetic comment tweak only\n"
                        "    return all(a < b for a, b in zip(xs, xs[1:]))\n"
                    ),
                    "cases": [{"args": [[1, 1, 2]], "expected": True}],
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "wasi_compare_implementations",
                "arguments": {
                    "entry_point": "remove_dups",
                    "reference_code": (
                        "def remove_dups(xs):\n    return [x for x in xs if xs.count(x) == 1]\n"
                    ),
                    "candidate_code": (
                        "from collections import Counter\n"
                        "def remove_dups(xs):\n"
                        "    c = Counter(xs)\n"
                        "    return [x for x in xs if c[x] == 1]\n"
                    ),
                    "inputs": [[[9, 4, 9, 3, 1, 3]], [[1, 1]], [[]]],
                },
            },
        },
    ]
    stdin = io.BytesIO("\n".join(json.dumps(r) for r in requests).encode("utf-8") + b"\n")
    stdout = io.BytesIO()
    serve(stdin, stdout)

    responses = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert [r["id"] for r in responses] == [1, 2, 3, 4, 5]
    assert len(responses[1]["result"]["tools"]) == 2

    first_fail = json.loads(responses[2]["result"]["content"][0]["text"])
    assert first_fail["status"] == "assertion_failed"
    assert first_fail["doctests_extracted"] == 1
    assert "circuit_breaker" not in first_fail

    anchored = json.loads(responses[3]["result"]["content"][0]["text"])
    assert anchored["status"] == "assertion_failed"
    assert anchored["unchanged_from_previous"] == "cosmetic_only"
    assert anchored["circuit_breaker"] == "ANCHORED_REVISION"
    assert "Replace its algorithm" in anchored["rewrite_instruction"]

    compared = json.loads(responses[4]["result"]["content"][0]["text"])
    assert compared["equivalent"] is True
    assert compared["passed"] == 3
    assert compared["ast_changed"] is True


def test_content_length_framing_and_error_handling():
    req = json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"}).encode("utf-8")
    framed_in = io.BytesIO(f"Content-Length: {len(req)}\r\n\r\n".encode("ascii") + req)
    framed_out = io.BytesIO()
    serve(framed_in, framed_out)
    raw_out = framed_out.getvalue()
    assert raw_out.startswith(b"Content-Length:")
    body = json.loads(raw_out.split(b"\r\n\r\n", 1)[1])
    assert body == {"jsonrpc": "2.0", "id": 9, "result": {}}

    svc = WasiVerifierService()
    try:
        bad = svc.verify({"code": "not valid python (((", "entry_point": "fn"})
        assert bad["status"] == "invalid_output"
    finally:
        svc.close()


@requires_wasi
def test_plugin_bundle_and_launcher_subprocess(tmp_path):
    plugin_root = Path(".agents/plugins/causalharness-wasi").resolve()
    manifest = json.loads((plugin_root / "plugin.json").read_text(encoding="utf-8"))
    mcp_cfg = json.loads((plugin_root / "mcp_config.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "causalharness-wasi"
    assert "wasi" in mcp_cfg["mcpServers"]
    assert (plugin_root / manifest["logo"]).is_file()

    script = str(plugin_root / "scripts" / "run-mcp.sh")
    reqs = [
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05"},
        },
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "wasi_verify_python",
                "arguments": {
                    "entry_point": "fib",
                    "code": (
                        "def fib(n):\n"
                        "    a, b = 0, 1\n"
                        "    for _ in range(n):\n"
                        "        a, b = b, a + b\n"
                        "    return a\n"
                    ),
                    "cases": [{"args": [0], "expected": 0}, {"args": [10], "expected": 55}],
                    "inputs": [[6]],
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "wasi_compare_implementations",
                "arguments": {
                    "entry_point": "sq",
                    "reference_code": "def sq(x):\n    return x * x\n",
                    "candidate_code": "def sq(x):\n    return abs(x)\n",
                    "inputs": [[0], [2]],
                },
            },
        },
    ]
    proc = subprocess.run(
        ["/bin/sh", script],
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        text=True,
        capture_output=True,
        cwd=tmp_path,
        check=True,
    )
    lines = [json.loads(line) for line in proc.stdout.strip().splitlines()]
    verified = json.loads(lines[1]["result"]["content"][0]["text"])
    assert verified["status"] == "passed" and verified["passed"] == 2
    assert verified["input_outputs"] == [{"args": [6], "value": 8}]

    diff_res = json.loads(lines[2]["result"]["content"][0]["text"])
    assert diff_res["equivalent"] is False
    assert diff_res["passed"] == 1 and "expected=4 actual=2" in diff_res["first_mismatch"]


@requires_wasi
def test_history_only_blocks_same_failed_check(monkeypatch):
    svc = WasiVerifierService()
    args = {"code": "def f(x): return x", "entry_point": "f"}

    def check(x):
        return {**args, "cases": [{"args": [x], "expected": x + 1}]}

    try:
        assert svc.verify({**args, "inputs": [[1]]})["status"] == "executed"
        assert "circuit_breaker" not in svc.verify(check(1))
        assert "circuit_breaker" not in svc.verify(check(2))
        assert "circuit_breaker" not in svc.verify({**check(1), "session_key": "other"})
        with monkeypatch.context() as m:
            m.setattr(svc, "_runner", lambda: pytest.fail("duplicate executed"))
            blocked = svc.verify(check(1))
            assert blocked["status"] == "duplicate_blocked" and not blocked["executed"]
        assert svc.verify({**check(1), "code": "def f(x): return x+1"})["status"] == "passed"
        assert svc.verify(check(1))["status"] == "assertion_failed"
    finally:
        svc.close()
