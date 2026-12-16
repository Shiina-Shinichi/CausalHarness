import json
from contextlib import contextmanager

import httpx
import pytest

from causalharness.provider import Client, ProviderError
from causalharness.schemas import Settings


def request(monkeypatch, response):
    @contextmanager
    def fake(method, url, **kwargs):
        assert method == "POST" and url == "http://localhost:8000/v1/chat/completions"
        assert not kwargs["follow_redirects"] and not kwargs["trust_env"]
        assert kwargs["headers"]["Authorization"] == "Bearer test-secret"
        payload = kwargs["json"]
        assert payload["model"] == "tiny" and payload["max_tokens"] == 512
        assert payload["seed"] == 42 and "timeout_s" not in payload
        assert payload["messages"][1] == {"role": "user", "content": "solve"}
        if isinstance(response, Exception):
            raise response
        yield response

    monkeypatch.setattr(httpx, "stream", fake)
    return Client(
        Settings(model="tiny", seed=42), "http://localhost:8000/v1/", "test-secret"
    ).complete("solve")


def test_optional_usage(monkeypatch):
    body = {"choices": [{"message": {"content": "def f(): pass"}}]}
    assert request(monkeypatch, httpx.Response(200, json=body)).tokens is None
    body["usage"] = {"prompt_tokens": 8, "completion_tokens": 11}
    assert request(monkeypatch, httpx.Response(200, json=body)).tokens == 19


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401, text="test-secret"),
        httpx.Response(200, json={}),
        httpx.Response(200, text="test-secret"),
        httpx.Response(200, text="x" * 513_000),
        httpx.ConnectError("test-secret"),
        httpx.ReadTimeout("test-secret"),
        httpx.Response(200, text=json.dumps({"choices": []})),
    ],
)
def test_failure_sanitized(monkeypatch, response):
    with pytest.raises(ProviderError) as err:
        request(monkeypatch, response)
    assert "test-secret" not in str(err.value)


@pytest.mark.parametrize(
    "url",
    ["http://remote.test", "https://secret@remote.test", "file:///tmp", "https://test/?q=secret"],
)
def test_protect_key(url):
    with pytest.raises(ValueError, match="API keys|base URL"):
        Client(Settings(model="test"), url, "secret")


def test_cli_repair_round_trip(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from causalharness.assets import PYTHON
    from causalharness.cli import app
    from causalharness.demo import DRAFT, FIXED

    if not PYTHON.path.is_file():
        pytest.skip("causalharness setup required")
    replies = iter([DRAFT, FIXED])

    @contextmanager
    def fake(method, url, **kwargs):
        message = {"content": next(replies)}
        yield httpx.Response(200, json={"choices": [{"message": message}]})

    monkeypatch.setattr(httpx, "stream", fake)
    monkeypatch.setenv("CAUSALHARNESS_BASE_URL", "http://localhost:12345/v1")
    monkeypatch.setenv("CAUSALHARNESS_API_KEY", "test-no-leak")
    result = CliRunner().invoke(app, ["run", "examples/is_sorted.json", "--out", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert next(tmp_path.rglob("final.py.txt")).read_text() == FIXED
    assert all("test-no-leak" not in p.read_text() for p in tmp_path.rglob("*") if p.is_file())
