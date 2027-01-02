"""Testes do sistema de temas TermSwarm 1.1.0.

Cobre:

* integridade dos quatro temas e de seus tokens/paletas;
* geração de CSS válido para cada tema;
* persistência e fallback de ``theme_name``;
* troca de tema em tempo real pela janela principal;
* aplicação das cores no terminal VTE;
* seletor de preferências com quatro cards funcionais;
* restauração do tema no startup (sequência equivalente à da aplicação).
"""

from __future__ import annotations

import os
import time
import types

import pytest

pytestmark = pytest.mark.skipif(
    not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
    reason="Testes de tema requerem GTK e um servidor gráfico.",
)

import gi  # noqa: E402

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from config.settings import Settings  # noqa: E402
from config.storage import SettingsStorage  # noqa: E402
from config.themes import (  # noqa: E402
    DEFAULT_THEME_ID,
    THEME_ORDER,
    THEMES,
    get_theme,
    gtk_color_definitions,
    normalize_theme_id,
)
from paths import THEME_CSS  # noqa: E402
from terminal.terminal_session import _rgba  # noqa: E402
from ui import preferences as preferences_ui  # noqa: E402
from ui import theme as theme_manager  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402


# --------------------------------------------------------------------- helpers
def pump(seconds: float = 0.15) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)


def wait_until(predicate, timeout: float = 8.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        pump(0.05)
        try:
            if predicate():
                return True
        except Exception:
            pass
    return False


class FakeApp:
    def __init__(self) -> None:
        self.quitted = False

    def add_window(self, _window) -> None:
        return None

    def quit(self) -> None:
        self.quitted = True


class FakeStorage:
    def __init__(self) -> None:
        self.saved: list[str] = []

    def save(self, settings) -> bool:
        self.saved.append(getattr(settings, "theme_name", "?"))
        return True


@pytest.fixture
def window(tmp_path):
    app = FakeApp()
    storage = FakeStorage()
    win = MainWindow(app, Settings(), storage, tmp_path / "runtime")
    pump(0.1)
    yield types.SimpleNamespace(win=win, app=app, storage=storage, tmp=tmp_path)
    if not win._closing:
        win.close_app()
    wait_until(lambda: app.quitted, timeout=8.0)
    pump(0.15)


def _all_children(widget):
    for child in getattr(widget, "get_children", lambda: [])():
        yield child
        yield from _all_children(child)


# ------------------------------------------------- 1. integridade dos temas
def test_existem_quatro_temas_na_ordem_prevista():
    assert THEME_ORDER == ("default", "galaxy", "forest", "graphite")
    assert set(THEMES) == set(THEME_ORDER)
    labels = [THEMES[t].label for t in THEME_ORDER]
    assert labels == ["Padrão", "Galaxy", "Forest", "Graphite"]


def test_cada_tema_possui_tokens_obrigatorios_com_hex_valido():
    required = {
        "bg_app", "bg_header", "bg_sidebar", "bg_terminal", "surface",
        "surface_alt", "border", "border_strong", "text_primary",
        "text_secondary", "text_muted", "accent", "accent_soft",
        "accent_contrast", "accent_overlay", "danger", "danger_soft",
        "success",
    }
    hex_re = __import__("re").compile(r"^#[0-9a-fA-F]{6}$")
    for theme_id in THEME_ORDER:
        colors = THEMES[theme_id].colors
        missing = required - set(colors)
        assert not missing, f"{theme_id} sem tokens {missing}"
        for name, value in colors.items():
            assert hex_re.match(value), f"{theme_id}.{name}={value} inválida"
        # Prévia com três cores.
        assert len(THEMES[theme_id].preview) == 3


def test_paleta_terminal_tem_16_cores_validas():
    hex_re = __import__("re").compile(r"^#[0-9a-fA-F]{6}$")
    for theme_id in THEME_ORDER:
        terminal = THEMES[theme_id].terminal
        assert len(terminal.palette) == 16
        for color in terminal.palette:
            assert hex_re.match(color)
        for attr in (
            "foreground", "background", "cursor", "cursor_text",
            "highlight_background", "highlight_foreground",
        ):
            assert hex_re.match(getattr(terminal, attr))


def test_tema_padrao_preserva_paleta_original():
    terminal = get_theme("default").terminal
    assert terminal.background.lower() == "#0f0f15"
    assert terminal.foreground.lower() == "#e5e3f0"
    assert terminal.palette[1].lower() == "#e06c87"


def test_normalize_theme_id_faz_fallback():
    assert normalize_theme_id("galaxy") == "galaxy"
    assert normalize_theme_id(None) == DEFAULT_THEME_ID
    assert normalize_theme_id("neon-inexistente") == DEFAULT_THEME_ID


# ------------------------------------------------- 2. CSS gerado
def test_definicoes_css_contem_todos_os_tokens():
    css = gtk_color_definitions("forest")
    assert "@define-color accent #38b878;" in css
    assert "@define-color bg_sidebar #101a15;" in css
    for token in THEMES["forest"].colors:
        assert f"@define-color {token} " in css


@pytest.mark.parametrize("theme_id", THEME_ORDER)
def test_css_completo_gera_provider_valido_para_cada_tema(theme_id):
    provider = Gtk.CssProvider()
    errors: list[str] = []
    provider.connect("parsing-error", lambda _p, _s, e: errors.append(str(e)))
    combined = (
        gtk_color_definitions(theme_id) + "\n" + THEME_CSS.read_text(encoding="utf-8")
    ).encode("utf-8")
    provider.load_from_data(combined)
    assert errors == [], f"Erros de CSS em {theme_id}: {errors}"


# ------------------------------------------------- 3. persistencia
def test_settings_persiste_theme_name_e_valida_valor_invalido():
    settings = Settings(theme_name="graphite")
    data = settings.to_dict()
    assert data["theme_name"] == "graphite"
    restored = Settings.from_dict(data)
    assert restored.theme_name == "graphite"

    bad = Settings.from_dict({"theme_name": "tema-que-nao-existe"})
    assert bad.theme_name == DEFAULT_THEME_ID

    # to_dict continua contendo a chave nova.
    assert "theme_name" in Settings().to_dict()


def test_storage_salva_e_carrega_tema(tmp_path):
    storage = SettingsStorage(tmp_path / "settings.json")
    assert storage.save(Settings(theme_name="galaxy")) is True
    loaded = SettingsStorage(tmp_path / "settings.json").load()
    assert loaded.theme_name == "galaxy"


# ------------------------------------------------- 4. troca ao vivo + VTE
def test_apply_theme_troca_ao_vivo_persiste_e_atualiza_modulo(window):
    win = window.win
    assert win.apply_theme("forest") is True
    pump(0.2)
    assert win.settings.theme_name == "forest"
    assert theme_manager.current_theme() == "forest"
    assert window.storage.saved[-1] == "forest"

    # Tema inválido cai no padrão sem quebrar.
    assert win.apply_theme("inexistente") is True
    assert win.settings.theme_name == DEFAULT_THEME_ID
    assert theme_manager.current_theme() == DEFAULT_THEME_ID


def test_apply_theme_recolore_terminal_vte(window):
    win = window.win
    session = win.manager.create_session()
    assert wait_until(lambda: session is not None and session.terminal is not None)

    captured = {}
    original_set_colors = session.terminal.set_colors

    def spy_set_colors(foreground, background, palette):
        captured["fg"] = foreground
        captured["bg"] = background
        captured["palette"] = palette
        return original_set_colors(foreground, background, palette)

    session.terminal.set_colors = spy_set_colors  # type: ignore[method-assign]

    win.apply_theme("galaxy")
    pump(0.2)

    assert captured, "set_colors do VTE não foi chamado na troca de tema"
    galaxy_bg = _rgba(get_theme("galaxy").terminal.background)
    assert abs(captured["bg"].red - galaxy_bg.red) < 0.01
    assert abs(captured["bg"].green - galaxy_bg.green) < 0.01
    assert abs(captured["bg"].blue - galaxy_bg.blue) < 0.01
    assert len(captured["palette"]) == 16


def test_seletor_de_preferencias_tem_4_cards_e_aplica_tema(window):
    win = window.win
    section = preferences_ui._build_theme_section(win)
    cards = [
        w for w in _all_children(section)
        if isinstance(w, Gtk.Button) and "theme-card" in w.get_style_context().list_classes()
    ]
    assert len(cards) == 4

    # Ordem visual: default, galaxy, forest, graphite. Clica em Forest (índice 2).
    cards[2].clicked()
    pump(0.25)
    assert win.settings.theme_name == "forest"
    assert theme_manager.current_theme() == "forest"

    # Card selecionado recebe a classe visual.
    selected = [
        c for c in cards
        if "theme-card-selected" in c.get_style_context().list_classes()
    ]
    assert len(selected) == 1
    assert selected[0] is cards[2]


# ------------------------------------------------- 5. restauracao no startup
def test_sequencia_de_startup_restaura_tema_salvo(tmp_path):
    storage = SettingsStorage(tmp_path / "settings.json")
    storage.save(Settings(theme_name="galaxy"))

    # Mesma sequencia de application.TermSwarmApplication.do_startup.
    loaded = SettingsStorage(tmp_path / "settings.json").load()
    provider = theme_manager.install_css(loaded.theme_name)
    try:
        assert loaded.theme_name == "galaxy"
        assert theme_manager.current_theme() == "galaxy"
        assert provider is not None
    finally:
        # Restaura o provider padrão para não influenciar outros testes.
        theme_manager.install_css(DEFAULT_THEME_ID)
