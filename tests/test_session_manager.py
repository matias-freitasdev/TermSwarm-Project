"""Verificações estruturais do SessionManager (sem abrir janela)."""

from __future__ import annotations

from gi.repository import GObject

from terminal.session_manager import SessionManager


def test_expected_gobject_signals_are_registered_on_the_class():
    for name in (
        "session-added",
        "session-removed",
        "session-closed",
        "active-changed",
        "spawn-failed",
    ):
        assert GObject.signal_lookup(name, SessionManager) != 0
