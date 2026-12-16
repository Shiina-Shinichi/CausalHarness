import pytest

from causalharness.assets import PYTHON
from causalharness.demo import DRAFT, FIXED, replay
from causalharness.sandbox import equivalent, open_sandbox
from causalharness.schemas import Case


@pytest.fixture(scope="module")
def runner():
    if not PYTHON.path.is_file():
        pytest.skip("run causalharness setup for WASI integration tests")
    with open_sandbox() as sandbox:
        yield sandbox


def check(runner, body, expected=6):
    return runner.check("def f(x):\n    " + body, "f", [Case(args=[3], expected=expected)])


def test_numbers_not_booleans():
    assert equivalent(1.0, 1)
    assert not equivalent([{"x": 1}], [{"x": True}])
    assert not equivalent([1, 2], [2, 1])


def test_corrupt_asset_cannot_load(tmp_path, monkeypatch):
    monkeypatch.setenv("CAUSALHARNESS_CACHE", str(tmp_path))
    PYTHON.path.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="Checksum"), open_sandbox():
        pytest.fail("corrupt asset used")


def test_demo_matches_real_guest(runner):
    task, demo = replay()
    assert runner.check(DRAFT, task.entry_point, task.public_cases) == demo.draft.check
    assert runner.check(FIXED, task.entry_point, task.public_cases) == demo.final.check


def test_no_ambient_authority(runner, monkeypatch):
    monkeypatch.setenv("CH_HOST_PROBE", "private")
    assert (
        check(runner, "import os\n    return os.getenv('CH_HOST_PROBE')", None).status == "passed"
    )
    assert check(runner, "return open('/etc/passwd').read()").status == "runtime_error"
    assert check(runner, "return open('/runtime/lib/new', 'w')").status == "runtime_error"
    assert check(runner, "import socket\n    return socket.socket()").status == "runtime_error"


def test_timeout_and_recovery(runner, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(runner, "timeout", 0.3)
        assert check(runner, "while True: pass").status == "timeout"
    assert check(runner, "print(x)\n    return x*2").status == "passed"
    assert check(runner, "return x/0").status == "runtime_error"
    assert check(runner, "return 'x' * 300_000_000").status == "runtime_error"
    assert check(runner, "return x*2").status == "passed"
