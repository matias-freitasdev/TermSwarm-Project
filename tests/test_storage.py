"""Testes da persistência em JSON (``~/.config/termswarm/settings.json``)."""

from __future__ import annotations

import json
import os
import stat

from config.settings import Settings
from config.storage import (
    SettingsStorage,
    default_config_dir,
    default_settings_path,
)


def test_default_paths_follow_xdg(monkeypatch, tmp_path):
    env = {"XDG_CONFIG_HOME": str(tmp_path / "xdg")}
    assert default_config_dir(env) == tmp_path / "xdg" / "termswarm"
    assert default_settings_path(env) == tmp_path / "xdg" / "termswarm" / "settings.json"


def test_default_paths_use_home_config_without_xdg(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    path = default_settings_path()
    assert path == tmp_path / ".config" / "termswarm" / "settings.json"


def test_load_missing_file_returns_defaults(tmp_path):
    storage = SettingsStorage(tmp_path / "nao" / "existe.json")
    assert storage.load() == Settings()


def test_save_and_load_roundtrip(tmp_path):
    path = tmp_path / "config" / "settings.json"
    storage = SettingsStorage(path)
    original = Settings(
        sidebar_width=310,
        font_size=13,
        scrollback_lines=25_000,
        window_width=1000,
        window_height=650,
        window_maximized=True,
    )
    assert storage.save(original) is True
    assert path.exists()
    assert storage.load() == original


def test_saved_file_is_plain_json_with_expected_keys_and_permissions(tmp_path):
    path = tmp_path / "settings.json"
    storage = SettingsStorage(path)
    storage.save(Settings(font_size=12))
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert data == {
        "sidebar_width": 264,
        "font_family": "JetBrains Mono",
        "font_size": 12,
        "scrollback_lines": 10000,
        "window_width": 1120,
        "window_height": 720,
        "window_maximized": False,
        "dont_show_close_confirmation": False,
        "confirm_terminal_deletion": True,
        "theme_name": "default",
        # Preferência booleana da restauração de workspace (Etapa 1); o
        # estado em si fica em workspace.json, nunca em settings.json.
        "restore_workspace": True,
        # Preferências de notificações inteligentes (Etapa 3).
        "notifications_enabled": True,
        "notify_completed": True,
        "notify_authorization": True,
        "notify_interaction": True,
        "notify_error": True,
        "notification_sound_enabled": True,
    }
    # Nenhum vestígio de sessões/processos no arquivo.
    for forbidden in ("session", "pid", "command", "process", "token"):
        assert forbidden not in raw.lower()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert raw.endswith("\n")


def test_save_is_atomic_and_leaves_no_temp_files(tmp_path):
    storage = SettingsStorage(tmp_path / "settings.json")
    for size in (11, 12, 13):
        assert storage.save(Settings(font_size=size)) is True
    entries = sorted(p.name for p in tmp_path.iterdir())
    assert entries == ["settings.json"]
    assert storage.load().font_size == 13


def test_corrupted_json_returns_defaults(tmp_path, caplog):
    path = tmp_path / "settings.json"
    path.write_text("{ isto não é json", encoding="utf-8")
    storage = SettingsStorage(path)
    with caplog.at_level("WARNING"):
        assert storage.load() == Settings()
    assert "inválido" in caplog.text.lower()


def test_non_object_json_returns_defaults(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("[1, 2, 3]", encoding="utf-8")
    assert SettingsStorage(path).load() == Settings()


def test_partial_file_merges_with_defaults(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"font_size": 14, "sidebar_width": 300}), encoding="utf-8")
    cfg = SettingsStorage(path).load()
    assert cfg == Settings(font_size=14, sidebar_width=300)
    assert cfg.scrollback_lines == Settings().scrollback_lines


def test_invalid_values_in_file_are_clamped_or_defaulted(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(
        json.dumps(
            {
                "sidebar_width": 99999,
                "font_size": "grande",
                "scrollback_lines": 1,
                "window_maximized": "sim",
            }
        ),
        encoding="utf-8",
    )
    cfg = SettingsStorage(path).load()
    assert cfg.sidebar_width == 560
    assert cfg.font_size == Settings().font_size
    assert cfg.scrollback_lines == 100
    assert cfg.window_maximized is False


def test_load_unreadable_path_returns_defaults(tmp_path):
    # Caminho cujo "arquivo" é, na verdade, um diretório.
    path = tmp_path / "settings.json"
    path.mkdir()
    assert SettingsStorage(path).load() == Settings()


def test_save_failure_returns_false_without_raising(tmp_path):
    blocker = tmp_path / "arquivo"
    blocker.write_text("x", encoding="utf-8")
    storage = SettingsStorage(blocker / "settings.json")
    assert storage.save(Settings()) is False
    # Nada temporário ficou para trás.
    assert blocker.read_text(encoding="utf-8") == "x"


def test_save_creates_private_parent_directory(tmp_path):
    directory = tmp_path / "config" / "termswarm"
    storage = SettingsStorage(directory / "settings.json")
    assert storage.save(Settings()) is True
    assert directory.is_dir()
