"""Preferências visuais do TermSwarm.

As preferências cobrem apenas aparência (nada relacionado a processos ou
sessões).  Todo valor é validado e limitado a uma faixa segura; qualquer
conteúdo inválido no arquivo de configuração é ignorado em favor do padrão.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any, Mapping

MIN_SIDEBAR_WIDTH = 180
MAX_SIDEBAR_WIDTH = 560
MIN_FONT_SIZE = 6
MAX_FONT_SIZE = 32
MIN_SCROLLBACK_LINES = 100
MAX_SCROLLBACK_LINES = 200_000
MIN_WINDOW_WIDTH = 640
MIN_WINDOW_HEIGHT = 400
MAX_WINDOW_DIMENSION = 10_000
MAX_FONT_FAMILY_LENGTH = 128

DEFAULT_SIDEBAR_WIDTH = 264
DEFAULT_FONT_FAMILY = "JetBrains Mono"
DEFAULT_FONT_SIZE = 11
DEFAULT_SCROLLBACK_LINES = 10_000
DEFAULT_WINDOW_WIDTH = 1120
DEFAULT_WINDOW_HEIGHT = 720

# Temas visuais (ids espelhados em config/themes.py; mantido aqui para
# validacao sem acoplar o modulo de persistencia a paletas).
DEFAULT_THEME_NAME = "default"
THEME_NAMES = ("default", "galaxy", "forest", "graphite")


def clamp(value: int, low: int, high: int) -> int:
    """Limita ``value`` ao intervalo ``[low, high]``."""
    return max(low, min(high, value))


def _as_int(value: Any, default: int, low: int, high: int) -> int:
    # ``bool`` é subclasse de ``int`` em Python; não deve virar número aqui.
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return clamp(value, low, high)
    if isinstance(value, float) and value == value and abs(value) != float("inf"):
        return clamp(int(value), low, high)
    if isinstance(value, str):
        try:
            return clamp(int(value.strip()), low, high)
        except (ValueError, TypeError):
            return default
    return default


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    return default


def _as_font_family(value: Any, default: str) -> str:
    if not isinstance(value, str):
        return default
    cleaned = "".join(ch for ch in value.strip() if ch >= " " and ch != "\x7f")
    cleaned = cleaned[:MAX_FONT_FAMILY_LENGTH].strip()
    return cleaned or default


@dataclass
class Settings:
    """Preferências persistidas entre execuções."""

    sidebar_width: int = DEFAULT_SIDEBAR_WIDTH
    font_family: str = DEFAULT_FONT_FAMILY
    font_size: int = DEFAULT_FONT_SIZE
    scrollback_lines: int = DEFAULT_SCROLLBACK_LINES
    window_width: int = DEFAULT_WINDOW_WIDTH
    window_height: int = DEFAULT_WINDOW_HEIGHT
    window_maximized: bool = False
    dont_show_close_confirmation: bool = False
    confirm_terminal_deletion: bool = True
    theme_name: str = DEFAULT_THEME_NAME
    restore_workspace: bool = True
    notifications_enabled: bool = True
    notify_completed: bool = True
    notify_authorization: bool = True
    notify_interaction: bool = True
    notify_error: bool = True
    notification_sound_enabled: bool = True

    def normalized(self) -> "Settings":
        """Retorna uma cópia com todos os valores dentro das faixas válidas."""
        theme_name = self.theme_name if self.theme_name in THEME_NAMES else DEFAULT_THEME_NAME
        return Settings(
            sidebar_width=clamp(int(self.sidebar_width), MIN_SIDEBAR_WIDTH, MAX_SIDEBAR_WIDTH),
            font_family=_as_font_family(self.font_family, DEFAULT_FONT_FAMILY),
            font_size=clamp(int(self.font_size), MIN_FONT_SIZE, MAX_FONT_SIZE),
            scrollback_lines=clamp(
                int(self.scrollback_lines), MIN_SCROLLBACK_LINES, MAX_SCROLLBACK_LINES
            ),
            window_width=clamp(
                int(self.window_width), MIN_WINDOW_WIDTH, MAX_WINDOW_DIMENSION
            ),
            window_height=clamp(
                int(self.window_height), MIN_WINDOW_HEIGHT, MAX_WINDOW_DIMENSION
            ),
            window_maximized=bool(self.window_maximized),
            dont_show_close_confirmation=self.dont_show_close_confirmation,
            confirm_terminal_deletion=self.confirm_terminal_deletion,
            theme_name=theme_name,
            restore_workspace=bool(self.restore_workspace),
            notifications_enabled=bool(self.notifications_enabled),
            notify_completed=bool(self.notify_completed),
            notify_authorization=bool(self.notify_authorization),
            notify_interaction=bool(self.notify_interaction),
            notify_error=bool(self.notify_error),
            notification_sound_enabled=bool(self.notification_sound_enabled),
        )

    def to_dict(self) -> dict[str, Any]:
        normalized = self.normalized()
        return {field.name: getattr(normalized, field.name) for field in fields(Settings)}

    @classmethod
    def from_dict(cls, data: Any) -> "Settings":
        """Constrói preferências a partir de um dicionário tolerante a erros."""
        defaults = cls()
        if not isinstance(data, Mapping):
            return defaults
        return cls(
            sidebar_width=_as_int(
                data.get("sidebar_width"),
                defaults.sidebar_width,
                MIN_SIDEBAR_WIDTH,
                MAX_SIDEBAR_WIDTH,
            ),
            font_family=_as_font_family(data.get("font_family"), defaults.font_family),
            font_size=_as_int(
                data.get("font_size"), defaults.font_size, MIN_FONT_SIZE, MAX_FONT_SIZE
            ),
            scrollback_lines=_as_int(
                data.get("scrollback_lines"),
                defaults.scrollback_lines,
                MIN_SCROLLBACK_LINES,
                MAX_SCROLLBACK_LINES,
            ),
            window_width=_as_int(
                data.get("window_width"),
                defaults.window_width,
                MIN_WINDOW_WIDTH,
                MAX_WINDOW_DIMENSION,
            ),
            window_height=_as_int(
                data.get("window_height"),
                defaults.window_height,
                MIN_WINDOW_HEIGHT,
                MAX_WINDOW_DIMENSION,
            ),
            window_maximized=_as_bool(data.get("window_maximized"), defaults.window_maximized),
            dont_show_close_confirmation=_as_bool(data.get("dont_show_close_confirmation"), defaults.dont_show_close_confirmation),
            confirm_terminal_deletion=_as_bool(data.get("confirm_terminal_deletion"), defaults.confirm_terminal_deletion),
            theme_name=(
                data.get("theme_name")
                if isinstance(data.get("theme_name"), str)
                and data.get("theme_name") in THEME_NAMES
                else defaults.theme_name
            ),
            restore_workspace=_as_bool(
                data.get("restore_workspace"), defaults.restore_workspace
            ),
            notifications_enabled=_as_bool(
                data.get(
                    "notifications_enabled",
                    data.get("enable_notifications", data.get("notifications")),
                ),
                defaults.notifications_enabled,
            ),
            notify_completed=_as_bool(
                data.get("notify_completed", data.get("notify_on_completed")),
                defaults.notify_completed,
            ),
            notify_authorization=_as_bool(
                data.get(
                    "notify_authorization",
                    data.get("notify_on_authorization", data.get("notify_permissions")),
                ),
                defaults.notify_authorization,
            ),
            notify_interaction=_as_bool(
                data.get("notify_interaction", data.get("notify_on_interaction")),
                defaults.notify_interaction,
            ),
            notify_error=_as_bool(
                data.get("notify_error", data.get("notify_on_error")),
                defaults.notify_error,
            ),
            notification_sound_enabled=_as_bool(
                data.get(
                    "notification_sound_enabled",
                    data.get("notification_sound", data.get("sound_enabled")),
                ),
                defaults.notification_sound_enabled,
            ),
        )


# Preferências individuais

def get_setting(name: str, default: Any = None) -> Any:
    """Obter uma preferência específica pelo nome."""
    try:
        from src.config.storage import SettingsStorage
        settings = SettingsStorage().load()
        value = getattr(settings, name, default)
        return value
    except Exception:
        return default


def set_setting(name: str, value: Any) -> bool:
    """Definir uma preferência específica pelo nome.

    Retorna ``True`` se a gravação foi bem-sucedida.
    """
    try:
        settings = SettingsStorage().load()
        setattr(settings, name, value)
        new_settings = settings.normalized()
        storage = SettingsStorage()
        return storage.save(new_settings)
    except Exception:
        return False