"""Testes da integração temporária com o shell (OSC 7)."""

from __future__ import annotations

import errno
import fcntl
import os
import pty
import select
import shutil
import signal
import subprocess
import termios
import time

import pytest

from terminal.shell_integration import (
    SESSION_ENV_VAR,
    ShellIntegration,
    bash_rcfile_content,
    detect_user_shell,
    zsh_zshrc_content,
    zsh_zshenv_content,
)

BASH = shutil.which("bash") or "/bin/bash"


# --------------------------------------------------------------------- shell
def test_detect_user_shell_prefers_valid_shell_from_env():
    assert detect_user_shell({"SHELL": BASH}) == BASH
    if os.path.exists("/bin/sh"):
        assert detect_user_shell({"SHELL": "/bin/sh"}) == "/bin/sh"


def test_detect_user_shell_ignores_missing_or_relative_values():
    result = detect_user_shell({"SHELL": "/nao/existe/bash"})
    assert os.path.isabs(result)
    assert os.access(result, os.X_OK)
    assert result in (os.path.abspath(BASH), "/bin/sh", "/bin/bash")

    result = detect_user_shell({"SHELL": "bash"})
    assert os.path.isabs(result)
    assert detect_user_shell({}) == result


# ------------------------------------------------------------ rcfile gerado
def test_bash_rcfile_loads_user_config_and_preserves_prompt_command():
    content = bash_rcfile_content()
    assert '. "$HOME/.bashrc"' in content
    assert "PROMPT_COMMAND=(__termswarm_osc7" in content
    assert '"__termswarm_osc7;${PROMPT_COMMAND}"' in content
    assert 'PROMPT_COMMAND="__termswarm_osc7"' in content
    assert "033]7;file://" in content


def test_bash_rcfile_is_valid_bash_syntax(tmp_path):
    rcfile = tmp_path / "bashrc"
    rcfile.write_text(bash_rcfile_content(), encoding="utf-8")
    completed = subprocess.run(
        [BASH, "-n", str(rcfile)], capture_output=True, text=True, timeout=10
    )
    assert completed.returncode == 0, completed.stderr


def test_zsh_files_reference_user_config_and_precmd_hook():
    zshenv = zsh_zshenv_content()
    zshrc = zsh_zshrc_content()
    assert ".zshenv" in zshenv and "ZDOTDIR" in zshenv
    assert ".zshrc" in zshrc
    assert "add-zsh-hook precmd __termswarm_osc7" in zshrc
    assert "033]7;file://" in zshrc


@pytest.mark.skipif(shutil.which("zsh") is None, reason="zsh não instalado")
def test_zsh_files_syntax_when_zsh_available(tmp_path):
    for name, content in ((".zshenv", zsh_zshenv_content()), (".zshrc", zsh_zshrc_content())):
        path = tmp_path / name
        path.write_text(content, encoding="utf-8")
        completed = subprocess.run(
            ["zsh", "-n", str(path)], capture_output=True, text=True, timeout=10
        )
        assert completed.returncode == 0, completed.stderr


# ------------------------------------------------------ arquivos e lançamento
def test_integration_writes_private_internal_files(tmp_path):
    base = tmp_path / "integ"
    integration = ShellIntegration(base, home="/home/alguem")
    assert integration.bash_rcfile.is_file()
    assert (base / "zsh" / ".zshenv").is_file()
    assert (base / "zsh" / ".zshrc").is_file()
    assert (base.stat().st_mode & 0o777) == 0o700
    integration.cleanup()
    assert not base.exists()


def test_build_launch_for_bash(tmp_path):
    integration = ShellIntegration(tmp_path / "integ", home="/home/alguem")
    base_env = {"PATH": "/usr/bin", "HOME": "/home/alguem", "TERMSWARM_SESSION_ID": "antigo"}
    launch = integration.build_launch(BASH, "instancia-7", base_env)

    assert launch.argv == [BASH, "--rcfile", str(integration.bash_rcfile)]
    assert launch.env["TERM"] == "xterm-256color"
    assert launch.env["COLORTERM"] == "truecolor"
    assert launch.env[SESSION_ENV_VAR] == "instancia-7"
    assert launch.env["TERMSWARM"] == "1"
    assert launch.env["HOME"] == "/home/alguem"
    # O ambiente original não é alterado.
    assert base_env[SESSION_ENV_VAR] == "antigo"
    assert "TERM" not in base_env


def test_build_launch_for_zsh_uses_zdotdir_shim(tmp_path):
    integration = ShellIntegration(tmp_path / "integ", home="/home/alguem")
    base_env = {"PATH": "/usr/bin", "ZDOTDIR": "/home/alguem/.config/zsh"}
    launch = integration.build_launch("/usr/bin/zsh", "instancia-8", base_env)

    assert launch.argv == ["/usr/bin/zsh", "-i"]
    assert launch.env["ZDOTDIR"] == str(integration.zsh_dir)
    assert launch.env["TERMSWARM_ZDOTDIR"] == str(integration.zsh_dir)
    assert launch.env["TERMSWARM_USER_ZDOTDIR"] == "/home/alguem/.config/zsh"


def test_build_launch_for_other_shells(tmp_path):
    integration = ShellIntegration(tmp_path / "integ", home="/home/alguem")
    launch = integration.build_launch("/usr/bin/fish", "instancia-9", {"PATH": "/usr/bin"})
    assert launch.argv == ["/usr/bin/fish"]
    assert launch.env[SESSION_ENV_VAR] == "instancia-9"
    assert "ZDOTDIR" not in launch.env
    assert "ZDOTDIR" not in {k for k in launch.env if k.startswith("TERMSWARM_Z")}


# ----------------------------------------------------- teste real com Bash/PTY
class PtyShell:
    """Shell interativo real conectado a um PTY, com HOME temporário."""

    def __init__(self, home, rcfile):
        self.master, slave = pty.openpty()
        env = {
            "HOME": str(home),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "TERM": "xterm-256color",
            "LANG": "C.UTF-8",
            "TERMSWARM_SESSION_ID": "teste-token-1",
        }

        def make_controlling_tty():
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

        self.proc = subprocess.Popen(
            [BASH, "--rcfile", str(rcfile)],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env=env,
            cwd=str(home),
            preexec_fn=make_controlling_tty,
            close_fds=True,
        )
        os.close(slave)
        self.buffer = b""

    def read_until(self, needles, timeout=10.0):
        """Lê do PTY até que todos os ``needles`` (bytes) tenham aparecido."""
        if isinstance(needles, (bytes, str)):
            needles = [needles]
        needles = [n.encode() if isinstance(n, str) else n for n in needles]
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if all(n in self.buffer for n in needles):
                return True
            ready, _, _ = select.select([self.master], [], [], 0.1)
            if not ready:
                if self.proc.poll() is not None:
                    break
                continue
            try:
                chunk = os.read(self.master, 65536)
            except OSError as exc:
                if exc.errno == errno.EIO:
                    break
                raise
            if not chunk:
                break
            self.buffer += chunk
        return all(n in self.buffer for n in needles)

    def send(self, text: str):
        os.write(self.master, text.encode())

    def close(self):
        try:
            os.killpg(os.getpgid(self.proc.pid), signal.SIGHUP)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=3)
        try:
            os.close(self.master)
        except OSError:
            pass


def test_real_bash_reports_osc7_and_keeps_user_prompt_command(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".bashrc").write_text(
        "export TERMSWARM_TESTE=ok\n"
        "PROMPT_COMMAND='echo MARCADOR_USUARIO'\n",
        encoding="utf-8",
    )
    integration = ShellIntegration(tmp_path / "integ", home=str(home))
    shell = PtyShell(home, integration.bash_rcfile)
    try:
        assert shell.read_until(
            ["\x1b]7;file://", f"{home}".encode(), b"MARCADOR_USUARIO"]
        ), shell.buffer[-2000:]

        # O aviso de OSC 7 deve vir antes do PROMPT_COMMAND do usuário.
        first = shell.buffer
        pos_osc = first.find(b"\x1b]7;file://")
        pos_user = first.find(b"MARCADOR_USUARIO")
        assert 0 <= pos_osc < pos_user

        # Ambiente preparado e configuração do usuário carregada.
        shell.send("echo \"$TERMSWARM_SESSION_ID|$TERM|$TERMSWARM_TESTE\"\n")
        assert shell.read_until("teste-token-1|xterm-256color|ok")

        # Mudança de diretório aparece em um novo OSC 7 no próximo prompt.
        # (Pode haver um OSC 7 atrasado do prompt anterior; esperamos o de /tmp.)
        shell.buffer = b""
        shell.send("cd /tmp && echo DIR_ALTERADO\n")
        assert shell.read_until([b"/tmp\x1b\\", b"DIR_ALTERADO"]), shell.buffer[-500:]
        tail = shell.buffer.split(b"\x1b]7;file://")[-1]
        assert tail.startswith(b"matias") or b"/tmp\x1b\\" in tail
        assert b"home\x1b\\" not in shell.buffer.split(b"DIR_ALTERADO")[-1]
    finally:
        shell.close()
        integration.cleanup()


def test_real_bash_handles_user_prompt_command_as_array(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".bashrc").write_text(
        "PROMPT_COMMAND=('echo ARRAY_UM' 'echo ARRAY_DOIS')\n",
        encoding="utf-8",
    )
    integration = ShellIntegration(tmp_path / "integ", home=str(home))
    shell = PtyShell(home, integration.bash_rcfile)
    try:
        assert shell.read_until(
            [b"\x1b]7;file://", b"ARRAY_UM", b"ARRAY_DOIS"], timeout=10.0
        ), shell.buffer[-2000:]
    finally:
        shell.close()
        integration.cleanup()


def test_real_bash_without_user_prompt_command_still_reports_osc7(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".bashrc").write_text("# rc mínimo\n", encoding="utf-8")
    integration = ShellIntegration(tmp_path / "integ", home=str(home))
    shell = PtyShell(home, integration.bash_rcfile)
    try:
        assert shell.read_until(b"\x1b]7;file://"), shell.buffer[-2000:]
    finally:
        shell.close()
        integration.cleanup()
