"""The sign-in experience for installed users: the token screen should be rare and self-explanatory."""

from __future__ import annotations

import argparse
import os
import sys
import time
import webbrowser
from pathlib import Path

import pytest

from avidbackup import __main_ui__ as launcher
from avidbackup import agent_service
from avidbackup.paths import ui_token_path
from avidbackup.webui.app import create_app


@pytest.fixture
def auth_on(backup_home, monkeypatch):
    monkeypatch.delenv("AVIDBACKUP_UI_AUTH", raising=False)
    return backup_home


@pytest.fixture
def opened(monkeypatch):
    """Capture the address handed to the browser instead of opening one."""
    urls: list[str] = []
    monkeypatch.setattr(webbrowser, "open", lambda url, *a, **k: urls.append(url) or True)
    return urls


def _token() -> str:
    return ui_token_path().read_text(encoding="utf-8").strip()


def _status(running: bool, url: str = "http://127.0.0.1:8787/") -> agent_service.AgentStatus:
    return agent_service.AgentStatus(
        installed=True, task_name="t", running=running, pid=4242 if running else None, ui_url=url
    )


# ---- the installer's "Open AvidBackup" step (`avidbackup agent open`) -----------------------


def test_agent_open_signs_you_in_when_the_app_is_already_running(auth_on, opened, monkeypatch, capsys):
    monkeypatch.setattr(agent_service, "get_agent_status", lambda: _status(True))
    assert agent_service.open_ui_or_start_agent(open_browser=True) == 0
    assert len(opened) == 1
    assert opened[0] == f"http://127.0.0.1:8787/login#t={_token()}"
    assert _token() not in capsys.readouterr().out  # the token is never printed


def test_agent_open_signs_you_in_after_starting_the_app(auth_on, opened, monkeypatch):
    monkeypatch.setattr(agent_service, "get_agent_status", lambda: _status(False))
    monkeypatch.setattr(agent_service, "start_agent", lambda: _status(True))
    monkeypatch.setattr(agent_service, "wait_for_ui_url", lambda since, timeout=20.0: "http://127.0.0.1:50289/")
    assert agent_service.open_ui_or_start_agent(open_browser=True) == 0
    assert opened == [f"http://127.0.0.1:50289/login#t={_token()}"]  # the port the new app really uses


def test_agent_open_without_a_browser_opens_nothing(auth_on, opened, monkeypatch):
    monkeypatch.setattr(agent_service, "get_agent_status", lambda: _status(True))
    agent_service.open_ui_or_start_agent(open_browser=False)
    assert opened == []


def test_agent_open_uses_the_plain_address_when_sign_in_is_off(backup_home, opened, monkeypatch):
    monkeypatch.setattr(agent_service, "get_agent_status", lambda: _status(True))
    agent_service.open_ui_or_start_agent(open_browser=True)
    assert opened == ["http://127.0.0.1:8787/"]


def test_signin_link_falls_back_to_the_plain_address_on_error(backup_home, monkeypatch):
    def boom(*a, **k):  # noqa: ANN002, ANN003
        raise RuntimeError("config unreadable")

    monkeypatch.setattr("avidbackup.store.load_config", boom)
    assert agent_service.signin_link("http://127.0.0.1:8787/") == "http://127.0.0.1:8787/"


# ---- the port the app is really using ---------------------------------------------------------


def test_running_app_address_is_the_one_it_recorded(backup_home, monkeypatch):
    monkeypatch.setattr(agent_service, "_running_agent_pid", lambda: 4242)
    agent_service.write_ui_url("http://127.0.0.1:50289/")
    assert agent_service.agent_ui_url() == "http://127.0.0.1:50289/"


def test_a_stale_record_is_ignored_when_no_app_is_running(backup_home, monkeypatch):
    agent_service.write_ui_url("http://127.0.0.1:50289/")
    monkeypatch.setattr(agent_service, "_running_agent_pid", lambda: None)
    assert agent_service.agent_ui_url() == "http://127.0.0.1:8787/"  # from settings, not the leftover


@pytest.mark.parametrize(
    "junk", ["", "https://evil.example/", "http://evil.example:8787/", "http://127.0.0.1:8787/../x", "javascript:alert(1)", "http://127.0.0.1:99999999/"]
)
def test_a_corrupt_or_foreign_record_is_never_used(backup_home, monkeypatch, junk):
    monkeypatch.setattr(agent_service, "_running_agent_pid", lambda: 4242)
    agent_service.ui_url_file().parent.mkdir(parents=True, exist_ok=True)
    agent_service.ui_url_file().write_text(junk, encoding="utf-8")
    assert agent_service.agent_ui_url() == "http://127.0.0.1:8787/"


@pytest.mark.parametrize("url", ["http://127.0.0.1:8787/", "http://localhost:9000/", "http://[::1]:8800/"])
def test_loopback_addresses_are_accepted(backup_home, monkeypatch, url):
    monkeypatch.setattr(agent_service, "_running_agent_pid", lambda: 1)
    agent_service.write_ui_url(url)
    assert agent_service.agent_ui_url() == url


def test_record_is_written_and_cleared(backup_home):
    agent_service.write_ui_url("http://127.0.0.1:50289/")
    assert agent_service.ui_url_file().read_text(encoding="utf-8").strip() == "http://127.0.0.1:50289/"
    agent_service.clear_ui_url()
    assert not agent_service.ui_url_file().exists()
    agent_service.clear_ui_url()  # clearing twice is fine


def test_waiting_ignores_a_record_from_an_earlier_run(backup_home):
    agent_service.write_ui_url("http://127.0.0.1:50289/")
    old = time.time() - 600
    os.utime(agent_service.ui_url_file(), (old, old))
    assert agent_service.wait_for_ui_url(time.time(), timeout=0.6) is None
    agent_service.write_ui_url("http://127.0.0.1:50301/")  # the new app wrote its address
    assert agent_service.wait_for_ui_url(time.time() - 5, timeout=2) == "http://127.0.0.1:50301/"


def test_token_command_prints_a_link_for_the_real_port(auth_on, monkeypatch, capsys):
    from avidbackup.main import cmd_token

    monkeypatch.setattr(agent_service, "_running_agent_pid", lambda: 4242)
    agent_service.write_ui_url("http://127.0.0.1:50289/")
    assert cmd_token(argparse.Namespace(rotate=False)) == 0
    out = capsys.readouterr().out
    assert f"Token: {_token()}" in out
    assert f"http://127.0.0.1:50289/login#t={_token()}" in out


# ---- the login page itself -----------------------------------------------------------------------


def test_login_page_explains_how_to_sign_in_and_where_the_token_is(auth_on):
    create_app()
    html = create_app().test_client().get("/login").get_data(as_text=True)
    assert "Start menu" in html and "Open UI" in html
    assert str(ui_token_path()) in html or str(ui_token_path()).replace("&", "&amp;") in html
    assert _token() not in html  # the page shows where the token is, never the token


def test_login_page_for_an_explicit_token_does_not_point_at_a_file(auth_on, monkeypatch):
    monkeypatch.setenv("AVIDBACKUP_UI_TOKEN", "my-own-token-12345")
    html = create_app().test_client().get("/login").get_data(as_text=True)
    assert "AVIDBACKUP_UI_TOKEN" in html and str(ui_token_path()) not in html
    assert "my-own-token-12345" not in html


def test_failed_sign_in_keeps_the_help_text(auth_on):
    client = create_app().test_client()
    client.get("/login")
    with client.session_transaction() as sess:
        csrf = sess["csrf_token"]
    resp = client.post("/login", data={"token": "wrong", "csrf_token": csrf, "next": "/"})
    assert resp.status_code == 401
    html = resp.get_data(as_text=True)
    assert "Invalid UI token" in html and "Start menu" in html


# ---- the installed (windowed) program ------------------------------------------------------------


def test_launcher_without_a_terminal_sends_output_to_the_void(monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(launcher, "_attach_parent_console", lambda: pytest.fail("must not attach for the UI launcher"))
    launcher._ensure_std_streams(interactive_cli=False)
    assert sys.stdout is not None and sys.stderr is not None
    print("harmless")  # does not raise


def test_launcher_prints_in_the_terminal_it_was_started_from(monkeypatch, tmp_path: Path):
    terminal = open(tmp_path / "console.txt", "w", encoding="utf-8")  # noqa: SIM115
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    def attach() -> bool:
        sys.stdout = terminal
        sys.stderr = terminal
        return True

    monkeypatch.setattr(launcher, "_attach_parent_console", attach)
    launcher._ensure_std_streams(interactive_cli=True)
    print("Token: abc")
    terminal.flush()
    assert (tmp_path / "console.txt").read_text(encoding="utf-8") == "Token: abc\n"
    terminal.close()


def test_launcher_falls_back_to_the_void_when_there_is_no_terminal(monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setattr(launcher, "_attach_parent_console", lambda: False)  # e.g. started from Explorer
    launcher._ensure_std_streams(interactive_cli=True)
    assert sys.stdout is not None
    print("harmless")


def test_redirected_output_is_left_alone(monkeypatch, tmp_path: Path):
    sink = open(tmp_path / "out.txt", "w", encoding="utf-8")  # noqa: SIM115
    monkeypatch.setattr(sys, "stdout", sink)
    monkeypatch.setattr(launcher, "_attach_parent_console", lambda: pytest.fail("output is redirected"))
    launcher._ensure_std_streams(interactive_cli=True)
    assert sys.stdout is sink
    sink.close()


def test_console_attach_is_windows_only(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    assert launcher._attach_parent_console() is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process tree")
def test_ancestor_lookup_finds_the_parent_chain():
    pids = launcher._ancestor_pids()
    assert pids and pids[0] == os.getppid()  # the parent comes first
    assert len(pids) == len(set(pids)) and os.getpid() not in pids
