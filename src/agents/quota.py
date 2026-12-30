"""Modelo, interpretação e apresentação de quota real de conta por provedor.

Nenhum dado é estimado: porcentagens só existem quando vêm de uma fonte real
(Codex app-server, status line oficial do Claude Code ou o próprio arquivo de
sessão do Gemini para o modelo).  Quando não há fonte confiável o estado é
``unavailable``.
"""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping

from agents.specs import provider_title

# Limiares de uso (percentual consumido).  A barra representa o uso: verde
# para pouco uso, amarelo intermediário, laranja próximo do limite e vermelho
# quase esgotado.
THRESHOLD_MEDIUM = 50.0
THRESHOLD_HIGH = 75.0
THRESHOLD_CRITICAL = 90.0

LEVEL_LOW = "low"
LEVEL_MEDIUM = "medium"
LEVEL_HIGH = "high"
LEVEL_CRITICAL = "critical"
LEVEL_UNAVAILABLE = "unavailable"

LEVEL_COLORS = {
    LEVEL_LOW: "#8fce8b",  # verde
    LEVEL_MEDIUM: "#e3c07b",  # amarelo
    LEVEL_HIGH: "#e39a6b",  # laranja
    LEVEL_CRITICAL: "#e06c87",  # vermelho
    LEVEL_UNAVAILABLE: "#5d5c70",  # cinza do tema
}

CODEX_SOURCE = "Codex app-server (JSON-RPC oficial)"
CLAUDE_SOURCE = "Claude Code statusLine (oficial)"
GEMINI_SOURCE = ""

GEMINI_QUOTA_MESSAGE = (
    "Quota da conta indisponível: o Gemini CLI não expõe quota para "
    "ferramentas externas. Use /stats dentro do Gemini para consultar."
)
GEMINI_REFRESH_HINT = "Sem fonte oficial externa de quota; consulte /stats no Gemini CLI."

OPENCODE_QUOTA_MESSAGE = (
    "Quota da conta indisponível: o OpenCode não expõe quota para "
    "ferramentas externas."
)
OPENCODE_SOURCE = ""


@dataclass(frozen=True)
class QuotaWindow:
    """Uma janela de quota real informada pelo provedor."""

    key: str
    label: str
    used_percent: float
    resets_at: float | None = None


@dataclass(frozen=True)
class QuotaSnapshot:
    """Último retrato confiável da quota de um provedor (compartilhado)."""

    provider: str
    status: str  # "ok" | "loading" | "unavailable"
    windows: tuple[QuotaWindow, ...] = ()
    message: str = ""
    source: str = ""
    fetched_at: float | None = None

    @classmethod
    def ok(
        cls,
        provider: str,
        windows: tuple[QuotaWindow, ...] | list[QuotaWindow],
        *,
        source: str,
        fetched_at: float,
    ) -> "QuotaSnapshot":
        return cls(
            provider=provider,
            status="ok",
            windows=tuple(windows),
            source=source,
            fetched_at=fetched_at,
        )

    @classmethod
    def loading(cls, provider: str, message: str, *, source: str = "") -> "QuotaSnapshot":
        return cls(provider=provider, status="loading", message=message, source=source)

    @classmethod
    def unavailable(
        cls, provider: str, message: str, *, source: str = ""
    ) -> "QuotaSnapshot":
        return cls(provider=provider, status="unavailable", message=message, source=source)

    @property
    def is_ok(self) -> bool:
        return self.status == "ok" and bool(self.windows)

    def primary_window(self) -> QuotaWindow | None:
        """Janela mais restritiva (maior uso); desempata pela ordem original."""
        if not self.is_ok:
            return None
        return max(self.windows, key=lambda window: window.used_percent)


@dataclass(frozen=True)
class QuotaPresentation:
    """Estado pronto para a barra da interface (sem dependência de GTK)."""

    available: bool
    level: str
    color: str
    fraction: float
    short_label: str
    tooltip: str
    used_percent: float | None = None
    window_label: str = ""


@dataclass(frozen=True)
class ClaudeStatus:
    """Dados sanitizados produzidos pela status line do Claude Code."""

    model_id: str | None = None
    model_display: str | None = None
    windows: tuple[QuotaWindow, ...] = ()
    has_rate_limits: bool = False

    @property
    def model_label(self) -> str | None:
        return self.model_display or self.model_id


# ----------------------------------------------------------------- números
def valid_percent(value: Any) -> float | None:
    """Converte um percentual real em ``float`` no intervalo [0, 100]."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0.0 or number > 100.0:
        return None
    return number


def _valid_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return number


def _epoch(value: Any) -> float | None:
    """Aceita epoch em segundos ou ISO-8601 e devolve segundos Unix."""
    number = _valid_number(value)
    if number is not None:
        return number if number > 0 else None
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        try:
            return parsed.timestamp()
        except (OverflowError, OSError, ValueError):
            return None
    return None


def usage_level(used_percent: Any) -> str:
    """Classifica o uso em verde/amarelo/laranja/vermelho."""
    percent = valid_percent(used_percent)
    if percent is None:
        return LEVEL_UNAVAILABLE
    if percent < THRESHOLD_MEDIUM:
        return LEVEL_LOW
    if percent < THRESHOLD_HIGH:
        return LEVEL_MEDIUM
    if percent < THRESHOLD_CRITICAL:
        return LEVEL_HIGH
    return LEVEL_CRITICAL


def duration_label(minutes: Any) -> str:
    """Rótulo de janela derivado de ``windowDurationMins`` (não da posição)."""
    number = _valid_number(minutes)
    if number is None or number <= 0:
        return "janela"
    total = int(round(number))
    if total == 300:
        return "5h"
    if total == 10080:
        return "7 dias"
    if total % 1440 == 0:
        return f"{total // 1440}d"
    if total % 60 == 0:
        return f"{total // 60}h"
    return f"{total} min"


def prune_expired(snapshot: QuotaSnapshot, now: float | None = None) -> QuotaSnapshot:
    """Descarta janelas cujo ``resets_at`` já passou (dado não é mais atual)."""
    if not snapshot.is_ok:
        return snapshot
    current = time.time() if now is None else now
    kept = tuple(
        window
        for window in snapshot.windows
        if window.resets_at is None or window.resets_at > current
    )
    if len(kept) == len(snapshot.windows):
        return snapshot
    if kept:
        return QuotaSnapshot(
            provider=snapshot.provider,
            status="ok",
            windows=kept,
            source=snapshot.source,
            fetched_at=snapshot.fetched_at,
        )
    return QuotaSnapshot.unavailable(
        snapshot.provider,
        "A janela de quota renovou; aguardando dados atualizados do provedor.",
        source=snapshot.source,
    )


# --------------------------------------------------------------- formatação
def format_percent(value: float) -> str:
    """Formata ``value`` com uma casa decimal, arredondando meia para cima.

    ``23.0`` vira ``23%``; ``23.25`` vira ``23,3%``; ``23.24`` vira ``23,2%``.
    """
    scaled = float(value) * 10.0
    rounded_int = math.floor(scaled + 0.5)
    if rounded_int % 10 == 0:
        return f"{rounded_int // 10}%"
    return f"{rounded_int // 10},{rounded_int % 10}%"


def format_age(seconds: float | None) -> str:
    if seconds is None:
        return "sem registro de atualização"
    seconds = max(0.0, float(seconds))
    if seconds < 2:
        return "agora"
    if seconds < 60:
        return f"há {int(seconds)} s"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"há {minutes} min"
    hours, rem = divmod(minutes, 60)
    if hours < 24:
        return f"há {hours} h {rem} min" if rem else f"há {hours} h"
    days, rem_hours = divmod(hours, 24)
    return f"há {days} d {rem_hours} h" if rem_hours else f"há {days} d"


def format_reset(resets_at: float | None, now: float | None = None) -> str:
    """Texto de renovação, por exemplo ``renova em 2h 15min (14:30)``."""
    if resets_at is None:
        return ""
    current = time.time() if now is None else now
    delta = resets_at - current
    if delta <= 0:
        return "renovação pendente"
    if delta < 60:
        relative = "em menos de 1min"
    elif delta < 3600:
        relative = f"em {int(math.ceil(delta / 60))}min"
    elif delta < 86400:
        hours = int(delta // 3600)
        minutes = int((delta % 3600) // 60)
        relative = f"em {hours}h {minutes}min" if minutes else f"em {hours}h"
    else:
        days = int(delta // 86400)
        hours = int((delta % 86400) // 3600)
        relative = f"em {days}d {hours}h" if hours else f"em {days}d"

    try:
        reset_dt = datetime.fromtimestamp(resets_at)
        now_dt = datetime.fromtimestamp(current)
    except (OverflowError, OSError, ValueError):
        return f"renova {relative}"
    if reset_dt.date() == now_dt.date():
        clock = reset_dt.strftime("%H:%M")
    else:
        clock = reset_dt.strftime("%d/%m %H:%M")
    return f"renova {relative} ({clock})"


def format_quota_tooltip(
    snapshot: QuotaSnapshot,
    *,
    now: float | None = None,
    refresh_hint: str | None = None,
) -> str:
    """Monta o texto explicativo da barra (janelas, renovação, fonte e idade)."""
    current = time.time() if now is None else now
    effective = prune_expired(snapshot, current)
    title = f"Quota {provider_title(snapshot.provider)}"
    lines: list[str] = []

    if not effective.is_ok:
        lines.append(title)
        if effective.status == "loading":
            lines.append(effective.message or "Consultando quota…")
        else:
            lines.append(effective.message or "Quota da conta indisponível.")
        if effective.source:
            lines.append(f"Fonte: {effective.source}.")
        if refresh_hint:
            lines.append(refresh_hint)
        return "\n".join(lines)

    lines.append(title)
    for window in effective.windows:
        used = format_percent(window.used_percent)
        remaining = format_percent(max(0.0, 100.0 - window.used_percent))
        detail = f"{window.label}: {used} usado ({remaining} restante)"
        reset_text = format_reset(window.resets_at, current)
        if reset_text:
            detail += f" · {reset_text}"
        lines.append(detail)
    if effective.source:
        lines.append(f"Fonte: {effective.source} (conta compartilhada entre sessões).")
    if effective.fetched_at is not None:
        lines.append(f"Atualizado {format_age(current - effective.fetched_at)}.")
    if refresh_hint:
        lines.append(refresh_hint)
    return "\n".join(lines)


def present_quota(
    snapshot: QuotaSnapshot,
    *,
    now: float | None = None,
    refresh_hint: str | None = None,
) -> QuotaPresentation:
    """Converte um snapshot no estado visual da barra (cores/limiares/estado)."""
    current = time.time() if now is None else now
    effective = prune_expired(snapshot, current)
    tooltip = format_quota_tooltip(snapshot, now=current, refresh_hint=refresh_hint)
    if not effective.is_ok:
        if effective.status == "loading":
            short = "consultando…"
        else:
            short = "indisponível"
        return QuotaPresentation(
            available=False,
            level=LEVEL_UNAVAILABLE,
            color=LEVEL_COLORS[LEVEL_UNAVAILABLE],
            fraction=0.0,
            short_label=short,
            tooltip=tooltip,
        )

    primary = effective.primary_window()
    assert primary is not None
    level = usage_level(primary.used_percent)
    return QuotaPresentation(
        available=True,
        level=level,
        color=LEVEL_COLORS[level],
        fraction=max(0.0, min(1.0, primary.used_percent / 100.0)),
        short_label=f"{format_percent(primary.used_percent)} · {primary.label}",
        tooltip=tooltip,
        used_percent=primary.used_percent,
        window_label=primary.label,
    )


# ----------------------------------------------------------------- parsers
def _clean_text(value: Any, limit: int = 160) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.split()).strip()
    if not cleaned:
        return None
    return cleaned[:limit]


def parse_codex_rate_limits(result: Any) -> tuple[QuotaWindow, ...]:
    """Interpreta ``result`` de ``account/rateLimits/read`` do Codex app-server.

    As janelas são classificadas por ``windowDurationMins`` (não pela posição
    ``primary``/``secondary``), aceitando também ``rateLimitsByLimitId.codex``.
    """
    if not isinstance(result, Mapping):
        return ()
    bucket: Mapping[str, Any] | None = None
    by_id = result.get("rateLimitsByLimitId")
    if isinstance(by_id, Mapping):
        candidate = by_id.get("codex")
        if isinstance(candidate, Mapping):
            bucket = candidate
    if bucket is None:
        candidate = result.get("rateLimits")
        if isinstance(candidate, Mapping):
            bucket = candidate
    if bucket is None:
        return ()

    windows: list[QuotaWindow] = []
    seen: set[str] = set()
    for position in ("primary", "secondary"):
        raw = bucket.get(position)
        if not isinstance(raw, Mapping):
            continue
        used = valid_percent(raw.get("usedPercent"))
        if used is None:
            continue
        minutes = _valid_number(raw.get("windowDurationMins"))
        if minutes is not None and minutes > 0:
            label = duration_label(minutes)
            key = f"codex-{int(round(minutes))}"
        else:
            label = "janela"
            key = f"codex-{position}"
        if key in seen:
            key = f"{key}-{position}"
        seen.add(key)
        resets_at = _epoch(raw.get("resetsAt"))
        if resets_at is None:
            resets_at = _epoch(raw.get("resetsAtIso"))
        windows.append(
            QuotaWindow(key=key, label=label, used_percent=used, resets_at=resets_at)
        )
    return tuple(windows)


def parse_claude_status_payload(data: Any) -> ClaudeStatus:
    """Interpreta o JSON sanitizado da status line do Claude Code."""
    if not isinstance(data, Mapping):
        return ClaudeStatus()

    model_id: str | None = None
    model_display: str | None = None
    model = data.get("model")
    if isinstance(model, Mapping):
        model_id = _clean_text(model.get("id"))
        model_display = _clean_text(model.get("display_name"))

    has_rate_limits = "rate_limits" in data and isinstance(data.get("rate_limits"), Mapping)
    windows: list[QuotaWindow] = []
    if has_rate_limits:
        rate_limits = data.get("rate_limits") or {}
        specs = (
            ("five_hour", "5h"),
            ("seven_day", "7 dias"),
            ("spend_limit", "limite de gastos"),
        )
        for key, label in specs:
            raw = rate_limits.get(key)
            if not isinstance(raw, Mapping):
                continue
            used = valid_percent(raw.get("used_percentage"))
            if used is None:
                continue
            resets_at = _epoch(raw.get("resets_at"))
            windows.append(
                QuotaWindow(
                    key=f"claude-{key}",
                    label=label,
                    used_percent=used,
                    resets_at=resets_at,
                )
            )
    return ClaudeStatus(
        model_id=model_id,
        model_display=model_display,
        windows=tuple(windows),
        has_rate_limits=has_rate_limits,
    )


_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/@:+-]{0,159}$")


def sanitize_model_id(value: Any) -> str | None:
    text = _clean_text(value, limit=160)
    if text is None or not _MODEL_RE.match(text):
        return None
    return text
