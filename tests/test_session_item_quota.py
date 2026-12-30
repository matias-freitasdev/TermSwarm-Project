"""Testes da barra de quota na linha de sessão (SessionItem/QuotaBar)."""

from __future__ import annotations

import time

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

from agents.quota import (  # noqa: E402
    LEVEL_COLORS,
    LEVEL_CRITICAL,
    LEVEL_LOW,
    QuotaSnapshot,
    QuotaWindow,
)
from agents.specs import AGENTS_BY_ID  # noqa: E402
from ui.session_item import QuotaBar, SessionItem  # noqa: E402


class _FakeSession:
    """Sessão fake: apenas o que a UI da linha consome."""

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


def _terminal_item():
    return SessionItem(_FakeSession(), on_delete=None, quota_runtime=None)


def _agent_item():
    session = _FakeSession("Gemini", agent_spec=AGENTS_BY_ID["gemini"])
    return SessionItem(session, on_delete=None, quota_runtime=None)


def _ok_snapshot(used_percent: float) -> QuotaSnapshot:
    window = QuotaWindow(key="primary", label="5h", used_percent=used_percent)
    return QuotaSnapshot.ok(
        "gemini",
        (window,),
        source="teste",
        fetched_at=time.time(),
    )


def test_terminal_item_nao_tem_barra_de_quota():
    item = _terminal_item()
    assert item.quota_bar is None
    assert item.quota_label is None
    assert item.quota_row is None


def test_item_de_agente_começa_indisponível():
    item = _agent_item()
    assert item.quota_bar is not None
    assert item.quota_label is not None
    assert not item.quota_bar._available
    assert item.quota_bar._level == "unavailable"
    assert item.quota_bar._fraction == 0.0


def test_apply_quota_atualiza_barra_imediatamente():
    item = _agent_item()
    assert item.quota_bar is not None
    item._apply_quota(_ok_snapshot(23.25))
    assert item.quota_bar._available is True
    assert item.quota_bar._level == LEVEL_LOW
    assert abs(item.quota_bar._fraction - 23.25 / 100.0) < 1e-9
    assert item.quota_bar._color == LEVEL_COLORS[LEVEL_LOW]


def test_apply_quota_critico():
    item = _agent_item()
    item._apply_quota(_ok_snapshot(95.0))
    assert item.quota_bar._available is True
    assert item.quota_bar._level == LEVEL_CRITICAL
    assert item.quota_bar._color == LEVEL_COLORS[LEVEL_CRITICAL]


def test_quota_bar_clampa_fracao():
    bar = QuotaBar()
    bar.set_state(-1.0, "#ffffff", True, "low")
    assert bar._fraction == 0.0
    bar.set_state(5.0, "#ffffff", True, "low")
    assert bar._fraction == 1.0
    bar.set_state(0.5, "#ffffff", False, "unavailable")
    assert bar._fraction == 0.5
    assert not bar._available
    assert bar._level == "unavailable"


def test_quota_bar_sem_alterar_quando_estado_igual():
    bar = QuotaBar()
    bar.set_state(0.5, "#ffffff", True, "low")
    before = (bar._fraction, bar._color, bar._available, bar._level)
    bar.set_state(0.5, "#ffffff", True, "low")
    after = (bar._fraction, bar._color, bar._available, bar._level)
    assert before == after
