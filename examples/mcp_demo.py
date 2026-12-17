"""Run the installed MCP server over stdio with an intentionally flawed draft."""

import json
import subprocess
import sys

bad = "def ordered(xs): return all(a < b for a,b in zip(xs,xs[1:]))"
fixed = bad.replace("a < b", "a <= b")
cases = [{"args": [[1, 1, 2]], "expected": True}, {"args": [[2, 1]], "expected": False}]
messages = [
    {
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "demo", "version": "1"},
        },
    },
    {"method": "notifications/initialized"},
    {"id": 2, "method": "tools/list"},
]
for i, code in enumerate([bad, bad, fixed], 3):
    messages.append(
        {
            "id": i,
            "method": "tools/call",
            "params": {
                "name": "wasi_verify_python",
                "arguments": {
                    "entry_point": "ordered",
                    "code": code,
                    "cases": cases,
                    "session_key": "demo",
                },
            },
        }
    )
messages.append(
    {
        "id": 6,
        "method": "tools/call",
        "params": {
            "name": "wasi_compare_implementations",
            "arguments": {
                "reference_code": "def ordered(xs): return xs == sorted(xs)",
                "candidate_code": fixed,
                "entry_point": "ordered",
                "inputs": [[[]], [[1, 1]], [[3, 1]], [[1, 2, 3]]],
            },
        },
    }
)
proc = subprocess.run(
    [sys.executable, "-m", "causalharness.mcp_server"],
    input="".join(json.dumps({"jsonrpc": "2.0", **m}) + "\n" for m in messages),
    text=True,
    capture_output=True,
    check=True,
    timeout=60,
)
responses = {msg["id"]: msg["result"] for msg in map(json.loads, proc.stdout.splitlines())}
print("Tools:", ", ".join(t["name"] for t in responses[2]["tools"]))
for i, expected in enumerate(["assertion_failed", "duplicate_blocked", "passed", "passed"], 3):
    payload = json.loads(responses[i]["content"][0]["text"])
    if payload.get("status") != expected:
        raise RuntimeError(payload)
    print(
        expected,
        payload.get("first_failure")
        or payload.get("circuit_breaker")
        or f"{payload['passed']}/{payload['total']}",
    )
