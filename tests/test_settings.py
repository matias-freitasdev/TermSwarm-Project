"""Testes das preferências visuais (validação, limites e normalização)."""

from __future__ import annotations

import math

import pytest

from config import settings as s
from config.settings import Settings


def test_defaults_are_sensible():
    cfg = Settings()
    assert cfg.sidebar_width == 264
    assert cfg.font_family == "JetBrains Mono"
    assert cfg.font_size == 11
    assert cfg.scrollback_lines == 10_000
    assert cfg.window_width == 1120
    assert cfg.window_height == 720
    assert cfg.window_maximized is False
    assert cfg.normalized() == cfg


def test_normalized_clamps_every_numeric_field():
    cfg = Settings(
        sidebar_width=1,
        font_size=999,
        scrollback_lines=5,
        window_width=-10,
        window_height=10**9,
    ).normalized()
    assert cfg.sidebar_width == s.MIN_SIDEBAR_WIDTH
    assert cfg.font_size == s.MAX_FONT_SIZE
    assert cfg.scrollback_lines == s.MIN_SCROLLBACK_LINES
    assert cfg.window_width == s.MIN_WINDOW_WIDTH
    assert cfg.window_height == s.MAX_WINDOW_DIMENSION


def test_normalized_upper_bounds():
    cfg = Settings(
        sidebar_width=10**6,
        font_size=0,
        scrollback_lines=10**9,
        window_width=10**9,
        window_height=0,
    ).normalized()
    assert cfg.sidebar_width == s.MAX_SIDEBAR_WIDTH
    assert cfg.font_size == s.MIN_FONT_SIZE
    assert cfg.scrollback_lines == s.MAX_SCROLLBACK_LINES
    assert cfg.window_width == s.MAX_WINDOW_DIMENSION
    assert cfg.window_height == s.MIN_WINDOW_HEIGHT


def test_to_dict_contains_only_visual_preferences():
    data = Settings().to_dict()
    assert set(data) == {
        "sidebar_width",
        "font_family",
        "font_size",
        "scrollback_lines",
        "window_width",
        "window_height",
        "window_maximized",
        "dont_show_close_confirmation",
        "confirm_terminal_deletion",
        "theme_name",
        "restore_workspace",
        "notifications_enabled",
        "notify_completed",
        "notify_authorization",
        "notify_interaction",
        "notify_error",
        "notification_sound_enabled",
    }
    # Nenhum conteúdo de sessão/processo é guardado em settings.json; a
    # restauração automática é apenas um booleano de preferência.
    assert "session" not in " ".join(data).lower()


def test_to_dict_normalizes_values():
    data = Settings(font_size=1, sidebar_width=9999).to_dict()
    assert data["font_size"] == s.MIN_FONT_SIZE
    assert data["sidebar_width"] == s.MAX_SIDEBAR_WIDTH


def test_roundtrip_from_dict():
    original = Settings(
        sidebar_width=300,
        font_family="DejaVu Sans Mono",
        font_size=14,
        scrollback_lines=25_000,
        window_width=1200,
        window_height=760,
        window_maximized=True,
    )
    restored = Settings.from_dict(original.to_dict())
    assert restored == original


@pytest.mark.parametrize("payload", [None, [], "texto", 42, object()])
def test_from_dict_non_mapping_returns_defaults(payload):
    assert Settings.from_dict(payload) == Settings()


def test_from_dict_empty_returns_defaults():
    assert Settings.from_dict({}) == Settings()


def test_from_dict_ignores_unknown_keys():
    cfg = Settings.from_dict({"font_size": 13, "inexistente": "x", "sessions": [1, 2]})
    assert cfg.font_size == 13
    assert cfg == Settings(font_size=13)


def test_from_dict_accepts_numeric_strings_and_floats():
    cfg = Settings.from_dict(
        {"sidebar_width": "300", "font_size": 12.0, "scrollback_lines": " 2500 "}
    )
    assert cfg.sidebar_width == 300
    assert cfg.font_size == 12
    assert cfg.scrollback_lines == 2500


@pytest.mark.parametrize(
    "value",
    [True, False, None, "abc", "12.5", [], {}, float("nan"), float("inf"), -math.inf],
)
def test_from_dict_rejects_invalid_numbers(value):
    cfg = Settings.from_dict({"font_size": value, "sidebar_width": value})
    assert cfg.font_size == s.DEFAULT_FONT_SIZE
    assert cfg.sidebar_width == s.DEFAULT_SIDEBAR_WIDTH


def test_from_dict_clamps_out_of_range_numbers():
    cfg = Settings.from_dict(
        {
            "sidebar_width": 10,
            "font_size": 500,
            "scrollback_lines": 1,
            "window_width": 1,
            "window_height": 999_999,
        }
    )
    assert cfg.sidebar_width == s.MIN_SIDEBAR_WIDTH
    assert cfg.font_size == s.MAX_FONT_SIZE
    assert cfg.scrollback_lines == s.MIN_SCROLLBACK_LINES
    assert cfg.window_width == s.MIN_WINDOW_WIDTH
    assert cfg.window_height == s.MAX_WINDOW_DIMENSION


def test_from_dict_sanitizes_font_family():
    assert Settings.from_dict({"font_family": "  Fira Code  "}).font_family == "Fira Code"
    assert Settings.from_dict({"font_family": "   "}).font_family == s.DEFAULT_FONT_FAMILY
    assert Settings.from_dict({"font_family": 123}).font_family == s.DEFAULT_FONT_FAMILY
    dirty = "Mono\x00\x07\x1f\n\t"
    assert Settings.from_dict({"font_family": dirty}).font_family == "Mono"
    huge = "A" * 500
    assert Settings.from_dict({"font_family": huge}).font_family == "A" * s.MAX_FONT_FAMILY_LENGTH


def test_from_dict_window_maximized_requires_real_bool():
    assert Settings.from_dict({"window_maximized": True}).window_maximized is True
    assert Settings.from_dict({"window_maximized": False}).window_maximized is False
    for wrong in ("true", "false", 1, 0, None, []):
        assert Settings.from_dict({"window_maximized": wrong}).window_maximized is False


def test_restore_workspace_default_e_roundtrip():
    assert Settings().restore_workspace is True
    assert Settings.from_dict({}).restore_workspace is True
    assert Settings.from_dict({"restore_workspace": False}).restore_workspace is False
    for wrong in ("false", 0, 1, None, []):
        assert Settings.from_dict({"restore_workspace": wrong}).restore_workspace is True
    original = Settings(restore_workspace=False, theme_name="forest")
    assert Settings.from_dict(original.to_dict()) == original


def test_clamp():
    assert s.clamp(5, 0, 10) == 5
    assert s.clamp(-5, 0, 10) == 0
    assert s.clamp(50, 0, 10) == 10
