"""The sandboxed ``claude`` runner. The real CLI is never invoked: the subprocess call is
monkeypatched or a fake executable stands in for it."""

import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any, get_args

import pytest
from claude_process import FakeProcesses, envelope

from atelier.collectors import discovery
from atelier.collectors.discovery import (
    DEFAULT_TIMEOUT,
    DISALLOWED_TOOLS,
    ENV_ALLOWLIST,
    ENV_FIXED,
    STEP_TOOLS,
    WEB_TOOLS,
    RunnerError,
    Step,
    default_runner,
    runner_command,
    step_rules,
    unwrap_envelope,
)

PAGE: Step = "unread page"  # a step without tools
FALLBACK: Step = "refused program page"
HOSTS = {FALLBACK: "a.org"}


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> FakeProcesses:
    rec = FakeProcesses(lambda _prompt: envelope("[1]"))
    monkeypatch.setattr(discovery, "subprocess", rec)
    return rec


def _value(args: list[str], flag: str) -> str:
    return args[args.index(flag) + 1]


def test_every_step_is_in_the_table() -> None:
    assert set(get_args(Step)) == set(STEP_TOOLS)


def test_a_step_that_searches_has_the_two_web_tools_and_no_others() -> None:
    args = runner_command("claude", step="web discovery")
    assert args[0] == "claude"
    assert "-p" in args
    assert _value(args, "--output-format") == "json"
    assert _value(args, "--tools") == "WebSearch,WebFetch"
    assert _value(args, "--allowedTools") == "WebSearch,WebFetch"
    disallowed = _value(args, "--disallowedTools").split(",")
    assert {"Bash", "Edit", "Write"} <= set(disallowed)
    assert not set(disallowed) & set(WEB_TOOLS)
    assert set(WEB_TOOLS) == {"WebSearch", "WebFetch"}
    assert tuple(disallowed) == DISALLOWED_TOOLS
    assert "--restricted" in args  # ignores user/project settings that could widen tools
    assert "--strict-mcp-config" in args
    assert _value(args, "--permission-mode") == "dontAsk"
    assert "--no-session-persistence" in args
    assert "--dangerously-skip-permissions" not in args


def test_a_step_that_reads_has_no_tools_and_is_denied_the_web_tools() -> None:
    args = runner_command("claude", step=PAGE)
    assert _value(args, "--tools") == ""  # `claude --help`: "" for none
    assert "--allowedTools" not in args
    disallowed = _value(args, "--disallowedTools").split(",")
    assert disallowed == [*DISALLOWED_TOOLS, "WebSearch", "WebFetch"]
    assert "--restricted" in args and "--strict-mcp-config" in args


@pytest.mark.parametrize("step", list(STEP_TOOLS))
def test_no_call_has_an_mcp_tool(step: Step) -> None:
    """``--tools`` does not touch the tools of MCP servers, and ``--strict-mcp-config`` leaves the CLI's
    own server, so they are denied by name."""
    args = runner_command("claude", step=step, host=HOSTS.get(step))
    assert "mcp__*" in _value(args, "--disallowedTools").split(",")
    assert "--strict-mcp-config" in args and "--mcp-config" not in args


def test_the_fallback_is_approved_for_one_host() -> None:
    args = runner_command("claude", step=FALLBACK, host="a.org")
    assert _value(args, "--tools") == "WebFetch"
    assert _value(args, "--allowedTools") == "WebFetch(domain:a.org)"
    assert _value(args, "--disallowedTools").split(",") == [*DISALLOWED_TOOLS, "WebSearch"]


def test_a_step_that_is_not_listed_cannot_start(recorder: FakeProcesses) -> None:
    with pytest.raises(ValueError, match="no such model call: 'new step'"):
        default_runner("p", step="new step")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        default_runner("p")  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        default_runner("p", step=PAGE, tools=WEB_TOOLS)  # type: ignore[call-arg]
    assert recorder.started == []


@pytest.mark.parametrize(
    ("step", "host", "said"),
    [
        (FALLBACK, None, "no host given"),
        ("web discovery", "a.org", "takes no host"),
        (PAGE, "a.org", "takes no host"),
        (FALLBACK, "a.org),WebFetch(domain:*", "odd host"),
        (FALLBACK, "*", "odd host"),
        (FALLBACK, "*.org", "odd host"),
        (FALLBACK, "localhost", "odd host"),
        (FALLBACK, "", "odd host"),
    ],
)
def test_a_host_is_a_plain_name_and_only_for_the_step_that_has_one(
    step: Step, host: str | None, said: str
) -> None:
    with pytest.raises(ValueError, match=said):
        step_rules(step, host)


@pytest.mark.parametrize("step", list(STEP_TOOLS))
def test_the_runner_gives_a_step_what_it_is_listed_with(
    recorder: FakeProcesses, step: Step
) -> None:
    host = HOSTS.get(step)
    default_runner("p", step=step, host=host)
    assert recorder.last.args == runner_command("claude", step=step, host=host)


def test_child_env_is_a_minimal_allowlist(
    recorder: FakeProcesses, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in (
        "CLAUDECODE",
        "CLAUDE_CODE_SESSION_ID",
        "CLAUDE_CODE_MESSAGING_TOKEN",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "OTHER_SECRET",
    ):
        monkeypatch.setenv(key, "x")
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("HOME", "/Users/someone")
    default_runner("p", step=PAGE)
    env = recorder.last.options["env"]
    assert set(env) <= {*ENV_ALLOWLIST, *ENV_FIXED}
    assert {k for k in env if k.startswith(("CLAUDE", "ANTHROPIC"))} == set(ENV_FIXED)
    assert "OTHER_SECRET" not in env
    assert env["PATH"] == "/usr/bin:/bin" and env["HOME"] == "/Users/someone"
    assert set(ENV_ALLOWLIST) == {
        "PATH",
        "HOME",
        "USER",
        "LOGNAME",
        "LANG",
        "LC_ALL",
        "TMPDIR",
        "SHELL",
    }


@pytest.mark.parametrize("step", list(STEP_TOOLS))
def test_no_call_is_given_your_instructions_memory_or_settings(
    recorder: FakeProcesses, step: Step
) -> None:
    default_runner("p", step=step, host=HOSTS.get(step))
    assert recorder.last.options["env"]["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] == "1"
    assert _value(recorder.last.args, "--setting-sources") == ""
    assert "--restricted" in recorder.last.args
    assert not {"--settings", "--add-dir", "--append-system-prompt", "--bare"} & set(
        recorder.last.args
    )


def test_temp_dir_ignores_cleanup_errors(
    recorder: FakeProcesses, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}
    real = tempfile.TemporaryDirectory

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(tempfile, "TemporaryDirectory", spy)
    default_runner("p", step=PAGE)
    assert seen.get("ignore_cleanup_errors") is True


def test_default_runner_sandbox(recorder: FakeProcesses) -> None:
    assert default_runner("PROMPT TEXT", step=PAGE) == "[1]"
    assert recorder.last.args == runner_command("claude", step=PAGE)
    assert "PROMPT TEXT" not in recorder.last.args  # the prompt goes on stdin, not argv
    assert recorder.last.input == "PROMPT TEXT"
    assert recorder.last.timeout == DEFAULT_TIMEOUT == 300
    cwd = Path(recorder.last.options["cwd"])
    assert recorder.last.listing == []  # a fresh, empty directory
    assert not cwd.exists()  # removed afterwards
    assert Path.cwd() not in cwd.parents and cwd != Path.cwd()


def test_timeout_and_executable_are_configurable(recorder: FakeProcesses) -> None:
    default_runner("p", step=PAGE, timeout=12.5, executable="/opt/claude")
    assert recorder.last.timeout == 12.5
    assert recorder.last.args[0] == "/opt/claude"


def test_non_zero_exit_raises(recorder: FakeProcesses) -> None:
    recorder.returncode = 1
    with pytest.raises(RunnerError, match="exited with status 1"):
        default_runner("p", step=PAGE)


def test_missing_binary_raises() -> None:
    with pytest.raises(RunnerError, match="not found"):
        default_runner("p", step=PAGE, executable="/nonexistent/claude-binary")


def test_os_error_raises(recorder: FakeProcesses) -> None:
    recorder.starting = PermissionError("denied")
    with pytest.raises(RunnerError, match=r"could not start \(PermissionError\)"):
        default_runner("p", step=PAGE)
    recorder.starting = None

    def gone(_prompt: str) -> str:
        raise OSError("the pipe broke")

    recorder.answer = gone
    with pytest.raises(RunnerError, match=r"could not start \(OSError\)"):
        default_runner("p", step=PAGE)


@pytest.mark.parametrize(
    "stdout",
    [
        "not json",
        "[]",
        json.dumps({"type": "result"}),
        json.dumps({"result": 5}),
        envelope("partial", is_error=True),
        envelope("x", subtype="error_max_turns"),
    ],
)
def test_bad_envelope_raises(stdout: str) -> None:
    with pytest.raises(RunnerError):
        unwrap_envelope(stdout)


def test_envelope_is_unwrapped() -> None:
    assert unwrap_envelope(envelope('[{"type": "lab"}]')) == '[{"type": "lab"}]'
    assert unwrap_envelope(json.dumps({"result": "ok"})) == "ok"  # minimal envelope


def test_fake_executable_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A real subprocess: the fake CLI echoes its cwd, argv and stdin back in an envelope."""
    script = tmp_path / "fake-claude"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "out = {'cwd': os.getcwd(), 'argv': sys.argv[1:], 'stdin': sys.stdin.read(),\n"
        "       'listing': os.listdir('.'), 'env': sorted(os.environ)}\n"
        "print(json.dumps({'type': 'result', 'subtype': 'success', 'is_error': False,\n"
        "                  'result': json.dumps(out)}))\n"
    )
    script.chmod(0o755)
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    seen = json.loads(default_runner("hello prompt", step=PAGE, executable=str(script), timeout=30))
    assert seen["stdin"] == "hello prompt"
    assert seen["listing"] == []
    assert {k for k in seen["env"] if k.startswith(("CLAUDE", "ANTHROPIC"))} == set(ENV_FIXED)
    assert seen["argv"] == runner_command(str(script), step=PAGE)[1:]
    assert os.path.realpath(seen["cwd"]) != os.path.realpath(os.getcwd())
    assert not Path(seen["cwd"]).exists()


def test_fake_executable_failure_and_timeout(tmp_path: Path) -> None:
    failing = tmp_path / "fail"
    failing.write_text("#!/bin/sh\necho oops >&2\nexit 3\n")
    failing.chmod(0o755)
    with pytest.raises(RunnerError, match="status 3"):
        default_runner("p", step=PAGE, executable=str(failing))
    slow = tmp_path / "slow"
    # A grandchild holding stdout open must not stretch the hard timeout.
    slow.write_text("#!/bin/sh\nsleep 30\necho done\n")
    slow.chmod(0o755)
    started = time.monotonic()
    with pytest.raises(RunnerError, match="timed out"):
        default_runner("p", step=PAGE, executable=str(slow), timeout=0.3)
    # far under the 30 s the grandchild holds stdout, with room for a loaded machine
    assert time.monotonic() - started < 15


def test_command_has_no_model_flag_by_default() -> None:
    assert "--model" not in runner_command("claude", step=PAGE)


def test_command_passes_the_model_when_set() -> None:
    args = runner_command("claude", step=PAGE, model="haiku")
    assert _value(args, "--model") == "haiku"


@pytest.mark.parametrize("bad", ["", "--help", "a b", "x;rm", "-m"])
def test_command_refuses_an_odd_model_name(bad: str) -> None:
    with pytest.raises(ValueError):
        runner_command("claude", step=PAGE, model=bad)


def test_default_runner_passes_its_model_on(recorder: FakeProcesses) -> None:
    default_runner("p", step=PAGE, model="sonnet")
    assert recorder.last.args == runner_command("claude", step=PAGE, model="sonnet")
