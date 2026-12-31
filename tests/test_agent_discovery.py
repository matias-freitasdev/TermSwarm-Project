"""Descoberta robusta de executáveis de agentes (Etapa de correção 2.4+).

Estes testes são herméticos: usam HOME e PATH temporários e não dependem
dos agentes reais instalados na máquina de desenvolvimento.  Cobrem:

* PATH normal e PATH gráfico reduzido;
* diretórios comuns do usuário (``~/.local/bin`` etc.);
* nvm com **todas** as versões instaladas (sem versão fixa) e alias default;
* fnm, volta, asdf, mise, pnpm, yarn e bun;
* precedência do PATH;
* symlinks quebrados, arquivos não executáveis e shebangs órfãos
  (evitação de falsos positivos);
* PATH aumentado;
* integração com :class:`AgentRuntime` e :class:`AgentSpec`;
* smoke test opcional de execução.
"""

from __future__ import annotations

import os
import stat

import pytest

from agents.discovery import (
    augmented_path,
    candidate_bin_dirs,
    find_agent_executable,
    probe_executable,
)
from agents.specs import AGENTS_BY_ID


# --------------------------------------------------------------------- helpers
def make_executable(path, content="#!/bin/sh\nexit 0\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def make_symlink(link_path, target):
    link_path.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(target, link_path)
    return link_path


def env_for(home, path="/usr/bin:/bin"):
    return {"PATH": path, "HOME": str(home)}


# ------------------------------------------------------------- PATH e comuns
def test_encontra_no_path_normal(tmp_path):
    bin_dir = tmp_path / "bin"
    make_executable(bin_dir / "codex")
    env = env_for(tmp_path / "home", path=str(bin_dir))

    found = find_agent_executable("codex", env=env, home=str(tmp_path / "home"))

    assert found == str((bin_dir / "codex").resolve()) or found == str(bin_dir / "codex")
    assert os.path.isfile(found) and os.access(found, os.X_OK)


def test_encontra_em_local_bin_com_path_grafico_reduzido(tmp_path):
    home = tmp_path / "home"
    make_executable(home / ".local" / "bin" / "codex")
    make_executable(home / ".local" / "bin" / "claude")
    env = env_for(home, path="/usr/local/sbin:/usr/local/bin:/usr/bin:/bin")

    assert find_agent_executable("codex", env=env, home=str(home)).endswith(
        os.path.join(".local", "bin", "codex")
    )
    assert find_agent_executable("claude", env=env, home=str(home)).endswith(
        os.path.join(".local", "bin", "claude")
    )


@pytest.mark.parametrize("rel", ["bin", ".bin", ".cargo/bin", ".opencode/bin"])
def test_diretorios_comuns_do_usuario(tmp_path, rel):
    home = tmp_path / "home"
    command = "zz-agent-" + rel.replace("/", "-").lstrip(".")
    make_executable(home / rel / command)
    env = env_for(home, path="/usr/bin:/bin")
    found = find_agent_executable(command, env=env, home=str(home))
    assert found is not None and rel.replace("/", os.sep) in found


# ----------------------------------------------------------------------- nvm
def test_nvm_varre_todas_as_versoes_sem_depender_de_versao_fixa(tmp_path):
    home = tmp_path / "home"
    # Apenas uma versao antiga instalada: ainda assim deve encontrar.
    old_bin = home / ".nvm" / "versions" / "node" / "v18.20.4" / "bin"
    make_executable(old_bin / "gemini")
    env = env_for(home, path="/usr/bin:/bin")

    found = find_agent_executable("gemini", env=env, home=str(home))
    assert found is not None
    assert "v18.20.4" in found


def test_nvm_mais_nova_versao_tem_preferencia(tmp_path):
    home = tmp_path / "home"
    old_bin = home / ".nvm" / "versions" / "node" / "v18.20.4" / "bin"
    new_bin = home / ".nvm" / "versions" / "node" / "v24.22.2" / "bin"
    make_executable(old_bin / "opencode")
    make_executable(new_bin / "opencode")
    env = env_for(home, path="/usr/bin:/bin")

    found = find_agent_executable("opencode", env=env, home=str(home))
    assert found is not None and "v24.22.2" in found


def test_nvm_alias_default_e_priorizado(tmp_path):
    home = tmp_path / "home"
    old_bin = home / ".nvm" / "versions" / "node" / "v18.20.4" / "bin"
    new_bin = home / ".nvm" / "versions" / "node" / "v24.22.2" / "bin"
    make_executable(old_bin / "gemini")
    make_executable(new_bin / "gemini")
    alias = home / ".nvm" / "alias"
    alias.mkdir(parents=True, exist_ok=True)
    (alias / "default").write_text("v18.20.4\n", encoding="utf-8")
    env = env_for(home, path="/usr/bin:/bin")

    found = find_agent_executable("gemini", env=env, home=str(home))
    assert found is not None and "v18.20.4" in found


def test_nvm_dir_customizado_por_env(tmp_path):
    home = tmp_path / "home"
    custom_nvm = tmp_path / "nvm-custom"
    bin_dir = custom_nvm / "versions" / "node" / "v20.10.0" / "bin"
    make_executable(bin_dir / "gemini")
    env = env_for(home, path="/usr/bin:/bin")
    env["NVM_DIR"] = str(custom_nvm)

    found = find_agent_executable("gemini", env=env, home=str(home))
    assert found is not None and str(bin_dir) in found


# ------------------------------------------------- demais gerenciadores
@pytest.mark.parametrize(
    "relative_dir,env_extra",
    [
        (".volta/bin", {}),
        (".asdf/shims", {}),
        (".local/share/mise/shims", {}),
        (".local/share/pnpm", {}),
        (".yarn/bin", {}),
        (".bun/bin", {}),
        (".local/share/fnm/node-versions/v22.0.0/installation/bin", {}),
    ],
)
def test_gerenciadores_de_versao_conhecidos(tmp_path, relative_dir, env_extra):
    home = tmp_path / "home"
    make_executable(home / relative_dir / "zz-mgr-agent")
    env = env_for(home, path="/usr/bin:/bin")
    env.update(env_extra)

    found = find_agent_executable("zz-mgr-agent", env=env, home=str(home))
    assert found is not None, relative_dir
    assert os.path.realpath(found).endswith("zz-mgr-agent")


def test_fnm_multishell_path(tmp_path):
    home = tmp_path / "home"
    multishell = tmp_path / "fnm-multishell"
    make_executable(multishell / "gemini")
    env = env_for(home, path="/usr/bin:/bin")
    env["FNM_MULTISHELL_PATH"] = str(multishell)

    assert find_agent_executable("gemini", env=env, home=str(home)) is not None


# ------------------------------------------------------------- precedência
def test_path_tem_precedencia_sobre_diretorios_extras(tmp_path):
    home = tmp_path / "home"
    path_bin = tmp_path / "pathbin"
    make_executable(path_bin / "codex", "#!/bin/sh\necho PATH\n")
    make_executable(home / ".local" / "bin" / "codex", "#!/bin/sh\necho LOCAL\n")
    env = env_for(home, path=str(path_bin))

    found = find_agent_executable("codex", env=env, home=str(home))
    assert os.path.dirname(found) == str(path_bin)


# ------------------------------------------------- falsos positivos
def test_symlink_quebrado_e_ignorado(tmp_path):
    home = tmp_path / "home"
    broken = home / ".local" / "bin" / "zz-broken-agent"
    make_symlink(broken, home / "nao-existe" / "agent")
    env = env_for(home, path="/usr/bin:/bin")

    assert find_agent_executable("zz-broken-agent", env=env, home=str(home)) is None


def test_symlink_quebrado_no_path_e_valido_no_extra(tmp_path):
    home = tmp_path / "home"
    path_bin = tmp_path / "pathbin"
    path_bin.mkdir()
    make_symlink(path_bin / "zz-agent", tmp_path / "missing-target")
    make_executable(home / ".local" / "bin" / "zz-agent")
    env = env_for(home, path=str(path_bin))

    found = find_agent_executable("zz-agent", env=env, home=str(home))
    assert found is not None and ".local" in found


def test_arquivo_nao_executavel_e_ignorado(tmp_path):
    home = tmp_path / "home"
    candidate = home / ".local" / "bin" / "zz-noexec"
    candidate.parent.mkdir(parents=True)
    candidate.write_text("sou um texto\n", encoding="utf-8")
    candidate.chmod(0o644)
    env = env_for(home, path="/usr/bin:/bin")

    assert find_agent_executable("zz-noexec", env=env, home=str(home)) is None


def test_shebang_env_com_interpretador_ausente_e_rejeitado(tmp_path):
    home = tmp_path / "home"
    bin_dir = home / ".nvm" / "versions" / "node" / "v24.0.0" / "bin"
    make_executable(
        bin_dir / "zz-orphan-cli",
        "#!/usr/bin/env zz-node-que-nao-existe\nconsole.log(1)\n",
    )
    env = env_for(home, path="/usr/bin:/bin")

    assert find_agent_executable("zz-orphan-cli", env=env, home=str(home)) is None


def test_shebang_env_resolve_interpretador_irmao(tmp_path):
    home = tmp_path / "home"
    bin_dir = home / ".nvm" / "versions" / "node" / "v24.0.0" / "bin"
    make_executable(bin_dir / "zz-node-fake", "#!/bin/sh\nexit 0\n")
    make_executable(
        bin_dir / "zz-cli",
        "#!/usr/bin/env zz-node-fake\nconsole.log(1)\n",
    )
    env = env_for(home, path="/usr/bin:/bin")

    found = find_agent_executable("zz-cli", env=env, home=str(home))
    assert found is not None


def test_shebang_absoluto_ausente_e_rejeitado(tmp_path):
    home = tmp_path / "home"
    make_executable(
        home / ".local" / "bin" / "zz-badshebang",
        "#!/zz/interpretador/inexistente\n",
    )
    env = env_for(home, path="/usr/bin:/bin")

    assert find_agent_executable("zz-badshebang", env=env, home=str(home)) is None


def test_comando_ausente_retorna_none(tmp_path):
    env = env_for(tmp_path / "home", path="/usr/bin:/bin")
    assert find_agent_executable("zz-comando-que-nao-existe-xyz", env=env) is None


# ------------------------------------------------------------- PATH aumentado
def test_augmented_path_preserva_original_e_anexa_extras(tmp_path):
    home = tmp_path / "home"
    nvm_bin = home / ".nvm" / "versions" / "node" / "v24.0.0" / "bin"
    nvm_bin.mkdir(parents=True)
    env = env_for(home, path="/usr/bin:/bin")

    augmented = augmented_path(env, str(home))

    assert augmented.startswith("/usr/bin:/bin")
    assert str(nvm_bin) in augmented
    # Nao duplica entradas.
    parts = augmented.split(os.pathsep)
    assert len(parts) == len(set(parts))


def test_candidate_dirs_so_retorna_existentes(tmp_path):
    home = tmp_path / "home"
    dirs = candidate_bin_dirs(str(home), env_for(home))
    assert all(os.path.isdir(d) for d in dirs)


# ------------------------------------------------------------- smoke test
def test_probe_executable_executa_version(tmp_path):
    binary = make_executable(tmp_path / "zz-probe", "#!/bin/sh\necho versao-123\n")
    ok, output = probe_executable(str(binary), env={"PATH": "/usr/bin:/bin"})
    assert ok and "versao-123" in output


def test_probe_executable_falha_em_script_quebrado(tmp_path):
    binary = make_executable(tmp_path / "zz-probe-fail", "#!/bin/sh\nexit 3\n")
    ok, _output = probe_executable(str(binary), env={"PATH": "/usr/bin:/bin"})
    assert ok is False


# ------------------------------------------------------------- integração
def test_agent_spec_usa_descoberta_ambiental(monkeypatch, tmp_path):
    home = tmp_path / "home"
    make_executable(home / ".local" / "bin" / "gemini")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    spec = AGENTS_BY_ID["gemini"]
    found = spec.find_executable()
    assert found is not None and found.endswith(os.path.join(".local", "bin", "gemini"))
    assert spec.is_installed() is True


def test_agent_spec_path_explicito_mantem_contrato(monkeypatch, tmp_path):
    # Mesmo com HOME contendo outro gemini, path explicito usa apenas o PATH dado.
    home = tmp_path / "home"
    make_executable(home / ".local" / "bin" / "gemini")
    explicit = tmp_path / "explicit-bin"
    explicit.mkdir()
    monkeypatch.setenv("HOME", str(home))

    spec = AGENTS_BY_ID["gemini"]
    assert spec.find_executable(path=str(explicit)) is None

    make_executable(explicit / "gemini")
    assert spec.find_executable(path=str(explicit)) == str(explicit / "gemini")


def test_runtime_detecta_quatro_agentes_com_path_grafico(tmp_path):
    from agents.runtime import AgentRuntime
    from agents.specs import AGENTS

    home = tmp_path / "home"
    # Codex e Claude em ~/.local/bin; Gemini e OpenCode no nvm.
    make_executable(home / ".local" / "bin" / "codex")
    make_executable(home / ".local" / "bin" / "claude")
    nvm_bin = home / ".nvm" / "versions" / "node" / "v24.22.2" / "bin"
    make_executable(nvm_bin / "gemini")
    make_executable(nvm_bin / "opencode")

    runtime = AgentRuntime(
        tmp_path / "runtime",
        home=str(home),
        env={"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home)},
        start_timer=False,
    )
    try:
        for spec in AGENTS:
            found = runtime.find_executable(spec)
            assert found is not None, f"{spec.id} não detectado com PATH gráfico reduzido"
            assert runtime.is_installed(spec)
    finally:
        runtime.shutdown()
