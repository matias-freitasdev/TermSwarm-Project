"""Especificações dos agentes de IA suportados pela barra "Nova aba"."""

from __future__ import annotations

import shutil
from dataclasses import dataclass

from agents.discovery import find_agent_executable


@dataclass(frozen=True)
class AgentSpec:
    """Descrição de um CLI de agente executado dentro de uma sessão real."""

    id: str
    label: str
    menu_label: str
    provider: str
    provider_label: str
    command: str
    # Nome do SVG de ícone local em ``src/resources/icons`` (sem extensão).
    icon: str = ""

    def find_executable(self, path: str | None = None) -> str | None:
        """Retorna o caminho do executável ou ``None``.

        Com ``path`` explícito, consulta apenas esse diretório/PATH (contrato
        antigo e determinístico para testes).  Sem ``path``, usa a descoberta
        robusta compartilhada, que além do ``PATH`` do processo procura em
        diretórios comuns e de gerenciadores de versão (nvm, volta, asdf,
        mise, pnpm, yarn, bun), essencial para o lançamento gráfico via
        arquivo ``.desktop``.
        """
        if path is not None:
            return shutil.which(self.command, path=path)
        return find_agent_executable(self.command)

    def is_installed(self, path: str | None = None) -> bool:
        return self.find_executable(path) is not None


# Ordem exigida no menu "Nova aba".
AGENTS: tuple[AgentSpec, ...] = (
    AgentSpec(
        id="codex",
        label="Codex",
        menu_label="Codex",
        provider="codex",
        provider_label="OpenAI",
        command="codex",
        icon="codex",
    ),
    AgentSpec(
        id="claude",
        label="Claude Code",
        menu_label="Claude Code",
        provider="claude",
        provider_label="Anthropic",
        command="claude",
        icon="claude",
    ),
    AgentSpec(
        id="gemini",
        label="Gemini",
        menu_label="Gemini CLI",
        provider="gemini",
        provider_label="Google",
        command="gemini",
        icon="gemini",
    ),
    AgentSpec(
        id="opencode",
        label="OpenCode",
        menu_label="OpenCode",
        provider="opencode",
        provider_label="",
        command="opencode",
        icon="opencode",
    ),
)

AGENTS_BY_ID: dict[str, AgentSpec] = {agent.id: agent for agent in AGENTS}


def provider_title(provider: str) -> str:
    titles = {
        "codex": "Codex (OpenAI)",
        "claude": "Claude Code (Anthropic)",
        "gemini": "Gemini (Google)",
        "opencode": "OpenCode",
    }
    return titles.get(provider, provider)
