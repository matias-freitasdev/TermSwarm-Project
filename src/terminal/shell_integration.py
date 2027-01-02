"""Integração temporária com o shell para reportar o diretório atual (OSC 7).

Nada é gravado em ``~/.bashrc`` ou ``~/.zshrc``: os arquivos de inicialização
são gerados em um diretório temporário da execução e carregam a configuração
normal do usuário antes de acrescentar o gancho de OSC 7.
"""

from __future__ import annotations

import logging
import os
import pwd
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

log = logging.getLogger(__name__)

SESSION_ENV_VAR = "TERMSWARM_SESSION_ID"

# Nome usado apenas dentro dos arquivos gerados.
_BASH_RCFILE_NAME = "bashrc"
_ZSH_ZDOTDIR_NAME = "zsh"

# Codifica o PWD em percent-encoding e imprime a sequência OSC 7.
# O laço roda em bytes (LC_ALL=C); caracteres multibyte viram %XX por byte.
_OSC7_FUNCTION_BASH = r"""
__termswarm_osc7() {
    local LC_ALL=C
    local s="$PWD" out="" c i
    for ((i = 0; i < ${#s}; i++)); do
        c="${s:i:1}"
        case "$c" in
            [a-zA-Z0-9/._~-]) out+="$c" ;;
            *) printf -v c '%%%02X' "'$c"; out+="$c" ;;
        esac
    done
    printf '\033]7;file://%s%s\033\\' "${HOSTNAME:-localhost}" "$out"
}
""".lstrip()

_OSC7_FUNCTION_ZSH = r"""
__termswarm_osc7() {
    emulate -L zsh
    setopt localoptions nomultibyte
    local s="$PWD" out="" c i
    for ((i = 1; i <= $#s; i++)); do
        c="${s[$i]}"
        case "$c" in
            [a-zA-Z0-9/._~-]) out+="$c" ;;
            *) printf -v c '%%%02X' "'$c"; out+="$c" ;;
        esac
    done
    printf '\033]7;file://%s%s\033\\' "${HOST:-localhost}" "$out"
}
""".lstrip()


def bash_rcfile_content() -> str:
    """Conteúdo do rcfile temporário do Bash."""
    return (
        "# TermSwarm - integração temporária do Bash (gerado automaticamente).\n"
        "# Carrega a configuração normal do usuário e acrescenta o aviso de diretório\n"
        "# (OSC 7), usado apenas para exibir o diretório atual na barra lateral.\n"
        'if [ -r "$HOME/.bashrc" ]; then\n'
        '    . "$HOME/.bashrc"\n'
        "fi\n"
        + _OSC7_FUNCTION_BASH
        + r"""
# Preserva um PROMPT_COMMAND existente (texto ou vetor) e executa o aviso
# de diretório antes dele.
if [[ "$(declare -p PROMPT_COMMAND 2>/dev/null)" == "declare -a"* ]]; then
    PROMPT_COMMAND=(__termswarm_osc7 "${PROMPT_COMMAND[@]}")
elif [[ -n "${PROMPT_COMMAND:-}" ]]; then
    PROMPT_COMMAND="__termswarm_osc7;${PROMPT_COMMAND}"
else
    PROMPT_COMMAND="__termswarm_osc7"
fi
"""
    )


def zsh_zshenv_content() -> str:
    """``.zshenv`` temporário: carrega o do usuário e preserva o ZDOTDIR correto."""
    return r"""# TermSwarm - integração temporária do Zsh (gerado automaticamente).
if [[ -r "${TERMSWARM_USER_ZDOTDIR:-$HOME}/.zshenv" ]]; then
    source "${TERMSWARM_USER_ZDOTDIR:-$HOME}/.zshenv"
fi
# Se o .zshenv do usuário alterou ZDOTDIR, respeita a nova pasta ao localizar
# os demais arquivos de inicialização dele.
if [[ -n "${ZDOTDIR:-}" && "$ZDOTDIR" != "$TERMSWARM_ZDOTDIR" ]]; then
    TERMSWARM_USER_ZDOTDIR="$ZDOTDIR"
fi
ZDOTDIR="$TERMSWARM_ZDOTDIR"
"""


def zsh_zshrc_content() -> str:
    """``.zshrc`` temporário: carrega o do usuário e registra o gancho precmd."""
    return (
        "# TermSwarm - integração temporária do Zsh (gerado automaticamente).\n"
        'if [[ -r "${TERMSWARM_USER_ZDOTDIR:-$HOME}/.zshrc" ]]; then\n'
        '    source "${TERMSWARM_USER_ZDOTDIR:-$HOME}/.zshrc"\n'
        "fi\n"
        + _OSC7_FUNCTION_ZSH
        + "\n"
        "autoload -Uz add-zsh-hook\n"
        "add-zsh-hook precmd __termswarm_osc7\n"
    )


@dataclass(frozen=True)
class ShellLaunch:
    """Argumentos e ambiente prontos para iniciar o shell de uma sessão."""

    argv: list[str]
    env: dict[str, str]


def detect_user_shell(env: Mapping[str, str] | None = None) -> str:
    """Escolhe o shell do usuário: ``$SHELL``, depois passwd, depois bash/sh."""
    environ = os.environ if env is None else env
    candidates: list[str] = []
    configured = environ.get("SHELL")
    if configured:
        candidates.append(configured)
    try:
        candidates.append(pwd.getpwuid(os.getuid()).pw_shell)
    except KeyError:
        pass
    candidates.extend(["/bin/bash", "/bin/sh"])
    for candidate in candidates:
        if (
            candidate
            and os.path.isabs(candidate)
            and os.path.isfile(candidate)
            and os.access(candidate, os.X_OK)
        ):
            return candidate
    return "/bin/sh"


class ShellIntegration:
    """Gera e mantém os arquivos temporários de integração do shell."""

    def __init__(self, base_dir: os.PathLike[str] | str, home: str | None = None) -> None:
        self.base_dir = Path(base_dir)
        self.home = os.path.expanduser("~") if home is None else home
        self.bash_rcfile = self.base_dir / _BASH_RCFILE_NAME
        self.zsh_dir = self.base_dir / _ZSH_ZDOTDIR_NAME
        self._write_files()

    def _write_files(self) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.bash_rcfile.write_text(bash_rcfile_content(), encoding="utf-8")
        self.zsh_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        (self.zsh_dir / ".zshenv").write_text(zsh_zshenv_content(), encoding="utf-8")
        (self.zsh_dir / ".zshrc").write_text(zsh_zshrc_content(), encoding="utf-8")

    def build_launch(
        self,
        shell_path: str,
        session_token: str,
        base_env: Mapping[str, str] | None = None,
        extra_env: Mapping[str, str] | None = None,
    ) -> ShellLaunch:
        """Monta ``argv`` e ``env`` para o shell, sem alterar o ambiente do app."""
        env = dict(os.environ if base_env is None else base_env)
        if extra_env:
            env.update({str(key): str(value) for key, value in extra_env.items()})
        # Valores essenciais do TermSwarm não podem ser sobrescritos por env de
        # integrações específicas de agente.
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        env[SESSION_ENV_VAR] = session_token
        env["TERMSWARM"] = "1"

        shell_name = os.path.basename(shell_path)
        if shell_name == "bash":
            argv = [shell_path, "--rcfile", str(self.bash_rcfile)]
        elif shell_name == "zsh":
            argv = [shell_path, "-i"]
            env["TERMSWARM_ZDOTDIR"] = str(self.zsh_dir)
            env["TERMSWARM_USER_ZDOTDIR"] = env.get("ZDOTDIR") or self.home
            env["ZDOTDIR"] = str(self.zsh_dir)
        else:
            argv = [shell_path]
        return ShellLaunch(argv=argv, env=env)

    def cleanup(self) -> None:
        """Remove os arquivos temporários (silenciosamente)."""
        shutil.rmtree(self.base_dir, ignore_errors=True)
