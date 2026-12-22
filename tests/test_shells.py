"""The `shells` setting: which shells the model gets a tool for, and commands run in PowerShell."""
from __future__ import annotations

import json
import os
import subprocess

import pytest

from fakes import FakeResponses, call, load_runtime, make_session, say, transcript
from freehand import cli, control, session
from freehand.runtime import agent, osutil

needs_powershell = pytest.mark.skipif(osutil.find_powershell() is None, reason="needs PowerShell")


def ps(command, cwd):
    env = dict(os.environ)
    out = subprocess.run(osutil.powershell_argv(osutil.find_powershell(), command, env), cwd=str(cwd), env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    return out.returncode, out.stdout.decode("utf-8").replace("\r\n", "\n")


@pytest.mark.parametrize("setting, names", [(None, ["bash"]), (["bash"], ["bash"]), ("powershell", ["powershell"]),
                                            (["powershell", "bash"], ["bash", "powershell"]), (["fish"], ["bash"]),
                                            ([], ["bash"]), (7, ["bash"])])
def test_the_setting_names_the_tools_and_bash_is_the_default(setting, names):
    assert agent.shells({"shells": setting}) == names
    specs = agent.tool_specs("me", names=agent.shells({"shells": setting}))
    assert [s["name"] for s in specs] == names
    assert all(s["parameters"]["required"] == ["command", "description"] for s in specs)


def test_the_default_leaves_what_the_model_sees_as_it_was(tmp_path):
    a = load_runtime(make_session(tmp_path, "http://127.0.0.1:9")).Agent(tmp_path / "session")
    assert [t["name"] for t in a.tools] == ["bash"]
    assert "commands run in bash -lc)" in session.environment(tmp_path)
    prompt = session.PROMPT.read_text(encoding="utf-8")
    assert "\nTool: bash.\n" in prompt           # what load_prompt rewrites for other shells


@needs_powershell
def test_the_model_runs_a_command_in_powershell_and_the_prompt_names_both_tools(tmp_path):
    srv = FakeResponses([[call("powershell", 1, command="$x = 20 + 22; \"answer=$x\"")],
                         [call("powershell", 2, command="exit 7")], [say("done")]])
    try:
        h = make_session(tmp_path, srv.url, shells=["bash", "powershell"])
        (h / "prompt.md").write_text(session.PROMPT.read_text(encoding="utf-8"), encoding="utf-8")
        assert load_runtime(h).Agent(h).run() == 0
    finally:
        srv.close()
    first = srv.requests[0]
    assert [t["name"] for t in first["tools"]] == ["bash", "powershell"]
    assert "Tools: bash, powershell." in json.dumps(first)
    shown = json.dumps(transcript(h))
    assert "answer=42" in shown and "[exit 7, " in shown
    kinds = [(e["name"], e["ok"]) for e in control.history(h) if e["type"] == "tool"]
    assert kinds == [("bash", True), ("bash", False)]      # every shell's command is shown the same way


def test_a_shell_that_is_not_offered_is_not_run(tmp_path):
    srv = FakeResponses([[call("powershell", 1, command="'ran'")], [say("done")]])
    try:
        h = make_session(tmp_path, srv.url)
        assert load_runtime(h).Agent(h).run() == 0
    finally:
        srv.close()
    assert "unknown tool powershell" in json.dumps(transcript(h))


@needs_powershell
@pytest.mark.parametrize("command, code, shown", [
    ("Write-Output 'привет ✓ a\\\\b \"q\"'", 0, "привет ✓ a\\\\b \"q\"\n"),
    ("1 + 1  # a comment at the end", 0, "2\n"),
    ("exit 5", 5, ""),
    ("$env:__FREEHAND_COMMAND + $env:__FREEHAND_START", 0, "\n"),
])
def test_a_powershell_command_arrives_as_written_and_gives_its_exit_code(tmp_path, command, code, shown):
    assert ps(command, tmp_path) == (code, shown)


@needs_powershell
@pytest.mark.parametrize("command, words", [("throw 'boom'", "boom"), ("Get-Item ./nope", "nope"), ("if (", "if (")])
def test_a_failed_powershell_command_says_why_in_plain_text(tmp_path, command, words):
    code, shown = ps(command, tmp_path)
    assert code == 1 and words in shown and "CLIXML" not in shown and "__fh" not in shown


@needs_powershell
def test_a_powershell_command_too_long_for_the_environment(tmp_path):
    assert ps("'" + "я" * 40000 + "'.Length", tmp_path) == (0, "40000\n")


def test_powershell_alone_does_not_ask_for_git_bash(monkeypatch):
    monkeypatch.setattr(osutil, "find_bash", lambda: None)
    monkeypatch.setattr(osutil, "find_powershell", lambda: "pwsh")
    assert "Git Bash" in cli.windows_problem("acp")
    session.save_setting("shells", ["powershell"])
    assert cli.windows_problem("acp") is None
    monkeypatch.setattr(osutil, "find_powershell", lambda: None)
    assert "PowerShell" in cli.windows_problem(None)
