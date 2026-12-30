"""Testes da identidade visual (ícone) das sessões na sidebar."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import ui.session_item as session_item_module  # noqa: E402
from agents.specs import AGENTS  # noqa: E402
from paths import ICONS_DIR  # noqa: E402
from ui.session_item import SessionItem, session_icon_name  # noqa: E402


class _FakeSession:
    def __init__(self, name: str = "Terminal 1", agent_spec=None) -> None:
        self.name = name
        self.cwd = None
        self.home = None
        self.agent_spec = agent_spec
        self.model_id = None
        self.model_display = None

    def connect(self, *args, **kwargs):
        return 0

    def disconnect(self, *args, **kwargs):
        pass


def test_terminal_sessions_kept_terminal_icon():
    assert session_icon_name(_FakeSession()) == "terminal"
    assert session_icon_name(_FakeSession(), selected=True) == "terminal-active"


def test_agent_sessions_use_agent_icon():
    for spec in AGENTS:
        session = _FakeSession(agent_spec=spec)
        assert session_icon_name(session) == spec.icon
        assert session_icon_name(session, selected=True) == f"{spec.icon}-active"


def test_agent_icon_svgs_exist():
    for spec in AGENTS:
        assert (ICONS_DIR / f"{spec.icon}.svg").is_file(), spec.icon
        assert (ICONS_DIR / f"{spec.icon}-active.svg").is_file(), spec.icon


def test_session_item_uses_agent_icon(monkeypatch):
    calls = []

    real = session_item_module.icon_pixbuf

    def spy(name, size=None):
        calls.append(name)
        return real(name, size)

    monkeypatch.setattr(session_item_module, "icon_pixbuf", spy)

    item = SessionItem(
        _FakeSession("Codex", agent_spec=AGENTS[0]),
        on_delete=None,
        quota_runtime=None,
    )
    assert calls[0] == "codex"
    item.set_selected(True)
    assert calls[-1] == "codex-active"
    item.set_selected(False)
    assert calls[-1] == "codex"


def test_session_item_terminal_keeps_terminal_icon(monkeypatch):
    calls = []

    real = session_item_module.icon_pixbuf

    def spy(name, size=None):
        calls.append(name)
        return real(name, size)

    monkeypatch.setattr(session_item_module, "icon_pixbuf", spy)

    item = SessionItem(_FakeSession(), on_delete=None, quota_runtime=None)
    assert calls[0] == "terminal"
    item.set_selected(True)
    assert calls[-1] == "terminal-active"
