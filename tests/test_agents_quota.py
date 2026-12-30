"""Testes do modelo, parsers e apresentação de quota real por provedor."""

from __future__ import annotations

import time

import pytest

from agents.quota import (
    CLAUDE_SOURCE,
    CODEX_SOURCE,
    GEMINI_QUOTA_MESSAGE,
    LEVEL_COLORS,
    LEVEL_CRITICAL,
    LEVEL_HIGH,
    LEVEL_LOW,
    LEVEL_MEDIUM,
    LEVEL_UNAVAILABLE,
    ClaudeStatus,
    QuotaSnapshot,
    QuotaWindow,
    duration_label,
    format_percent,
    format_quota_tooltip,
    format_reset,
    parse_claude_status_payload,
    parse_codex_rate_limits,
    present_quota,
    prune_expired,
    usage_level,
    valid_percent,
)
from agents.specs import AGENTS, AGENTS_BY_ID, provider_title


# ------------------------------------------------------------------ catálogo
def test_agents_catalog_has_exact_menu_order_and_providers():
    assert [agent.label for agent in AGENTS] == [
        "Codex",
        "Claude Code",
        "Gemini",
        "OpenCode",
    ]
    assert [(a.id, a.provider_label, a.command) for a in AGENTS] == [
        ("codex", "OpenAI", "codex"),
        ("claude", "Anthropic", "claude"),
        ("gemini", "Google", "gemini"),
        ("opencode", "", "opencode"),
    ]
    assert AGENTS_BY_ID["gemini"].menu_label == "Gemini CLI"
    assert AGENTS_BY_ID["opencode"].menu_label == "OpenCode"
    assert AGENTS_BY_ID["opencode"].icon == "opencode"


def test_provider_title_is_explicit_per_provider():
    assert "OpenAI" in provider_title("codex")
    assert "Anthropic" in provider_title("claude")
    assert "Google" in provider_title("gemini")


# ------------------------------------------------------------------ números
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, 0.0),
        (12.5, 12.5),
        (100, 100.0),
        (-0.1, None),
        (100.1, None),
        (float("nan"), None),
        (float("inf"), None),
        (True, None),
        ("42", None),
        (None, None),
    ],
)
def test_valid_percent_rejects_invented_or_invalid_values(value, expected):
    assert valid_percent(value) == expected


@pytest.mark.parametrize(
    ("percent", "level"),
    [
        (0, LEVEL_LOW),
        (49.9, LEVEL_LOW),
        (50, LEVEL_MEDIUM),
        (74.9, LEVEL_MEDIUM),
        (75, LEVEL_HIGH),
        (89.9, LEVEL_HIGH),
        (90, LEVEL_CRITICAL),
        (100, LEVEL_CRITICAL),
        (None, LEVEL_UNAVAILABLE),
        ("10", LEVEL_UNAVAILABLE),
    ],
)
def test_usage_level_colors_follow_thresholds(percent, level):
    assert usage_level(percent) == level
    assert level in LEVEL_COLORS


def test_threshold_colors_are_distinct_and_in_expected_family():
    assert LEVEL_COLORS[LEVEL_LOW] == "#8fce8b"  # verde
    assert LEVEL_COLORS[LEVEL_MEDIUM] == "#e3c07b"  # amarelo
    assert LEVEL_COLORS[LEVEL_HIGH] == "#e39a6b"  # laranja
    assert LEVEL_COLORS[LEVEL_CRITICAL] == "#e06c87"  # vermelho
    assert len({LEVEL_COLORS[k] for k in (LEVEL_LOW, LEVEL_MEDIUM, LEVEL_HIGH, LEVEL_CRITICAL)}) == 4


@pytest.mark.parametrize(
    ("minutes", "expected"),
    [
        (300, "5h"),
        (10080, "7 dias"),
        (1440, "1d"),
        (120, "2h"),
        (15, "15 min"),
        (None, "janela"),
        (0, "janela"),
        (-5, "janela"),
        ("300", "janela"),
    ],
)
def test_duration_label_uses_duration_not_position(minutes, expected):
    assert duration_label(minutes) == expected


def test_format_percent_and_reset():
    assert format_percent(23.0) == "23%"
    assert format_percent(23.25) == "23,3%"
    now = 1_800_000_000.0
    assert "em 2min" in format_reset(now + 120, now)
    assert "em 2h 15min" in format_reset(now + 8100, now)
    assert "em 1d 2h" in format_reset(now + 93600, now)
    assert format_reset(now - 5, now) == "renovação pendente"
    assert format_reset(None, now) == ""


# -------------------------------------------------------------------- Codex
def test_parse_codex_rate_limits_classifies_windows_by_duration():
    result = {
        "rateLimits": {
            "primary": {
                "usedPercent": 63.5,
                "windowDurationMins": 300,
                "resetsAt": 1_900_000_000,
            },
            "secondary": {
                "usedPercent": 21,
                "windowDurationMins": 10080,
                "resetsAt": 1_900_500_000,
            },
        }
    }
    windows = parse_codex_rate_limits(result)
    assert [(w.label, w.used_percent, w.resets_at) for w in windows] == [
        ("5h", 63.5, 1_900_000_000),
        ("7 dias", 21.0, 1_900_500_000),
    ]


def test_parse_codex_rate_limits_uses_duration_even_if_primary_is_weekly():
    result = {
        "rateLimits": {
            "primary": {"usedPercent": 10, "windowDurationMins": 10080, "resetsAt": 1},
            "secondary": {"usedPercent": 55, "windowDurationMins": 300, "resetsAt": 2},
        }
    }
    windows = parse_codex_rate_limits(result)
    assert [(w.label, w.key) for w in windows] == [
        ("7 dias", "codex-10080"),
        ("5h", "codex-300"),
    ]


def test_parse_codex_rate_limits_accepts_by_limit_id_and_iso_reset():
    result = {
        "rateLimits": None,
        "rateLimitsByLimitId": {
            "codex": {
                "primary": {
                    "usedPercent": 42,
                    "windowDurationMins": 300,
                    "resetsAt": "2030-01-02T03:04:05Z",
                }
            }
        },
    }
    windows = parse_codex_rate_limits(result)
    assert len(windows) == 1
    assert windows[0].label == "5h"
    assert windows[0].used_percent == 42.0
    assert windows[0].resets_at == 1893553445.0


@pytest.mark.parametrize(
    "result",
    [
        None,
        {},
        {"rateLimits": None},
        {"rateLimits": {}},
        {"rateLimits": {"primary": None, "secondary": None}},
        {"rateLimits": {"primary": {"usedPercent": None, "windowDurationMins": 300}}},
        {"rateLimits": {"primary": {"usedPercent": 120, "windowDurationMins": 300}}},
        {"rateLimits": {"primary": {"usedPercent": -1, "windowDurationMins": 300}}},
        {"rateLimits": {"primary": {"usedPercent": "50", "windowDurationMins": 300}}},
        {"rateLimitsByLimitId": {"outro": {"primary": {"usedPercent": 50}}}},
    ],
)
def test_parse_codex_rate_limits_never_invents_windows_for_missing_or_invalid_data(result):
    assert parse_codex_rate_limits(result) == ()


# ------------------------------------------------------------------- Claude
def test_parse_claude_status_payload_reads_model_and_rate_limits():
    payload = {
        "session_id": "abc",
        "model": {"id": "claude-sonnet-4-5", "display_name": "Sonnet 4.5"},
        "rate_limits": {
            "five_hour": {
                "used_percentage": 31,
                "resets_at": 1_900_000_000,
            },
            "seven_day": {
                "used_percentage": 72.5,
                "resets_at": 1_900_500_000,
            },
            "spend_limit": {"used_percentage": 4, "resets_at": None},
        },
    }
    status = parse_claude_status_payload(payload)
    assert isinstance(status, ClaudeStatus)
    assert status.model_id == "claude-sonnet-4-5"
    assert status.model_label == "Sonnet 4.5"
    assert status.has_rate_limits is True
    assert [(w.key, w.label, w.used_percent) for w in status.windows] == [
        ("claude-five_hour", "5h", 31.0),
        ("claude-seven_day", "7 dias", 72.5),
        ("claude-spend_limit", "limite de gastos", 4.0),
    ]


def test_parse_claude_status_payload_without_rate_limits_is_not_quota():
    status = parse_claude_status_payload(
        {"model": {"id": "claude-opus-4-1", "display_name": "Opus 4.1"}}
    )
    assert status.model_label == "Opus 4.1"
    assert status.has_rate_limits is False
    assert status.windows == ()
    assert parse_claude_status_payload(None).model_label is None


def test_parse_claude_status_payload_ignores_invalid_windows():
    status = parse_claude_status_payload(
        {
            "rate_limits": {
                "five_hour": {"used_percentage": 150},
                "seven_day": {"used_percentage": "10"},
                "spend_limit": None,
            }
        }
    )
    assert status.has_rate_limits is True
    assert status.windows == ()


# ----------------------------------------------------------- snapshot/tooltip
def _snapshot(*windows, provider="codex", fetched_at=None):
    return QuotaSnapshot.ok(
        provider,
        windows,
        source=CODEX_SOURCE if provider == "codex" else CLAUDE_SOURCE,
        fetched_at=time.time() if fetched_at is None else fetched_at,
    )


def test_present_quota_uses_most_restrictive_window():
    now = 1_800_000_000.0
    snapshot = _snapshot(
        QuotaWindow("5h", "5h", 23.0, now + 3600),
        QuotaWindow("7d", "7 dias", 81.0, now + 86400),
        fetched_at=now - 12,
    )
    presentation = present_quota(snapshot, now=now)
    assert presentation.available is True
    assert presentation.level == LEVEL_HIGH
    assert presentation.color == LEVEL_COLORS[LEVEL_HIGH]
    assert presentation.fraction == pytest.approx(0.81)
    assert presentation.short_label == "81% · 7 dias"
    assert "7 dias: 81% usado (19% restante)" in presentation.tooltip
    assert "renova em" in presentation.tooltip
    assert "Fonte:" in presentation.tooltip
    assert "há 12 s" in presentation.tooltip
    assert "conta compartilhada" in presentation.tooltip


def test_present_quota_loading_and_unavailable_never_show_percentage():
    loading = present_quota(
        QuotaSnapshot.loading("codex", "Consultando…", source=CODEX_SOURCE)
    )
    assert loading.available is False
    assert loading.level == LEVEL_UNAVAILABLE
    assert loading.color == LEVEL_COLORS[LEVEL_UNAVAILABLE]
    assert loading.fraction == 0.0
    assert loading.short_label == "consultando…"
    assert "%" not in loading.short_label

    unavailable = present_quota(
        QuotaSnapshot.unavailable("gemini", GEMINI_QUOTA_MESSAGE),
        refresh_hint="Consulte /stats.",
    )
    assert unavailable.available is False
    assert unavailable.short_label == "indisponível"
    assert "%" not in unavailable.short_label
    assert "%" not in unavailable.tooltip
    assert "não expõe quota" in unavailable.tooltip
    assert "Consulte /stats." in unavailable.tooltip


def test_present_quota_color_progression_for_real_percentages():
    now = 1_800_000_000.0
    expected = [
        (10, LEVEL_LOW, LEVEL_COLORS[LEVEL_LOW]),
        (60, LEVEL_MEDIUM, LEVEL_COLORS[LEVEL_MEDIUM]),
        (80, LEVEL_HIGH, LEVEL_COLORS[LEVEL_HIGH]),
        (95, LEVEL_CRITICAL, LEVEL_COLORS[LEVEL_CRITICAL]),
    ]
    for percent, level, color in expected:
        snapshot = _snapshot(QuotaWindow("5h", "5h", float(percent), now + 60), fetched_at=now)
        result = present_quota(snapshot, now=now)
        assert (result.level, result.color) == (level, color)
        assert result.fraction == pytest.approx(percent / 100.0)


def test_prune_expired_discards_stale_windows_and_marks_unavailable():
    now = 1_800_000_000.0
    snapshot = _snapshot(
        QuotaWindow("5h", "5h", 10.0, now - 1),
        QuotaWindow("7d", "7 dias", 20.0, now + 60),
        fetched_at=now,
    )
    pruned = prune_expired(snapshot, now)
    assert pruned.is_ok
    assert [w.key for w in pruned.windows] == ["7d"]
    assert prune_expired(snapshot, now) is snapshot or pruned is not snapshot

    all_expired = prune_expired(
        _snapshot(QuotaWindow("5h", "5h", 10.0, now - 1), fetched_at=now), now
    )
    assert not all_expired.is_ok
    assert all_expired.status == "unavailable"
    assert not present_quota(all_expired, now=now).available


def test_tooltip_for_unavailable_includes_source_and_hint():
    snapshot = QuotaSnapshot.unavailable(
        "claude", "Aguardando a primeira resposta.", source=CLAUDE_SOURCE
    )
    tooltip = format_quota_tooltip(snapshot, refresh_hint="Dica")
    assert "Claude Code (Anthropic)" in tooltip
    assert "Aguardando a primeira resposta." in tooltip
    assert "Fonte:" in tooltip
    assert "Dica" in tooltip
    assert "%" not in tooltip
