"""Aplicação GTK do TermSwarm e tratamento de sinais de encerramento."""

from __future__ import annotations

import logging
import shutil
import signal
import tempfile
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from config.settings import Settings  # noqa: E402
from config.storage import SettingsStorage  # noqa: E402
from paths import APP_LOGO  # noqa: E402
from ui.main_window import MainWindow  # noqa: E402
from ui.theme import install_css  # noqa: E402

log = logging.getLogger(__name__)

APP_ID = "io.github.termswarm.TermSwarm"


class TermSwarmApplication(Gtk.Application):
    """Ciclo de vida da aplicação: preferências, janela e sinais fatais."""

    def __init__(self) -> None:
        # NON_UNIQUE: cada execução é independente e não depende de D-Bus.
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self.window: MainWindow | None = None
        self.settings: Settings | None = None
        self.storage: SettingsStorage | None = None
        self.runtime_dir: Path | None = None
        self._signal_sources: list[int] = []

    # ------------------------------------------------------------- startup
    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        GLib.set_application_name("TermSwarm")
        GLib.set_prgname("termswarm")

        gtk_settings = Gtk.Settings.get_default()
        if gtk_settings is not None:
            gtk_settings.set_property("gtk-application-prefer-dark-theme", True)

        # Ícone padrão de todas as janelas/diálogos (a mesma logo do .desktop).
        try:
            if APP_LOGO.is_file():
                Gtk.Window.set_default_icon_from_file(str(APP_LOGO))
        except Exception as exc:  # pragma: no cover - ícone opcional
            log.debug("Ícone padrão não carregado: %s", exc)

        self.storage = SettingsStorage()
        self.settings = self.storage.load()
        install_css(self.settings.theme_name)
        # Arquivos temporários de integração do shell (removidos ao sair).
        self.runtime_dir = Path(tempfile.mkdtemp(prefix="termswarm-"))

        # Encerramento controlado quando o sistema pede para finalizar o app.
        for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            source_id = GLib.unix_signal_add(
                GLib.PRIORITY_HIGH, signum, self._on_unix_signal, signum
            )
            if source_id:
                self._signal_sources.append(source_id)

    def do_activate(self) -> None:
        if self.window is not None:
            self.window.present()
            return
        self.window = MainWindow(self, self.settings, self.storage, self.runtime_dir)
        self.window.show_all()
        self.window.start()
        if self.settings.window_maximized:
            self.window.maximize()

    def _on_unix_signal(self, signum: int) -> bool:
        log.info("Sinal %s recebido; encerrando sessões e saindo", signum)
        if self.window is not None:
            self.window.close_app()
        else:
            self.quit()
        # Mantém o handler instalado: sinais repetidos durante a limpeza não
        # devem abortar o encerramento controlado.
        return True

    # ------------------------------------------------------------ shutdown
    def do_shutdown(self) -> None:
        Gtk.Application.do_shutdown(self)
        for source_id in self._signal_sources:
            try:
                GLib.source_remove(source_id)
            except Exception:  # pragma: no cover - fonte já removida
                pass
        self._signal_sources = []
        if self.storage is not None and self.settings is not None:
            self.storage.save(self.settings)
        if self.runtime_dir is not None:
            shutil.rmtree(self.runtime_dir, ignore_errors=True)
            self.runtime_dir = None
