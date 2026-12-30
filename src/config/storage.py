"""Persistência local das preferências em JSON.

O arquivo fica em ``$XDG_CONFIG_HOME/termswarm/settings.json`` (por padrão
``~/.config/termswarm/settings.json``) e é escrito de forma atômica.  Nenhuma
informação sobre sessões ou processos é armazenada.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Mapping

from config.settings import Settings

log = logging.getLogger(__name__)

APP_DIR_NAME = "termswarm"
SETTINGS_FILE_NAME = "settings.json"


def default_config_dir(env: Mapping[str, str] | None = None) -> Path:
    """Diretório de configuração seguindo a especificação XDG."""
    environ = os.environ if env is None else env
    base = environ.get("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config"
    )
    return Path(base) / APP_DIR_NAME


def default_settings_path(env: Mapping[str, str] | None = None) -> Path:
    return default_config_dir(env) / SETTINGS_FILE_NAME


class SettingsStorage:
    """Leitura e gravação das preferências visuais."""

    def __init__(self, path: os.PathLike[str] | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_settings_path()

    def load(self) -> Settings:
        """Carrega as preferências; qualquer falha resulta nos padrões."""
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return Settings()
        except OSError as exc:
            log.warning("Não foi possível ler %s: %s", self.path, exc)
            return Settings()
        try:
            data = json.loads(raw)
        except (ValueError, TypeError) as exc:
            log.warning("Arquivo de preferências inválido (%s); usando padrões.", exc)
            return Settings()
        return Settings.from_dict(data)

    def save(self, settings: Settings) -> bool:
        """Grava as preferências atomicamente. Retorna ``True`` em caso de sucesso."""
        payload = json.dumps(settings.to_dict(), ensure_ascii=False, indent=2) + "\n"
        tmp_name: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".settings-", suffix=".tmp", dir=str(self.path.parent)
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, self.path)
            tmp_name = None
            return True
        except OSError as exc:
            log.warning("Não foi possível gravar %s: %s", self.path, exc)
            return False
        finally:
            if tmp_name is not None:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
