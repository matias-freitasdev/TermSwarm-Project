"""Especificações dos agentes de IA suportados pela barra "Nova aba"."""

from __future__ import annotations

import shutil
from dataclasses import dataclass


@dataclass(frozen=True)
class AgentSpec:
    """Descrição de um CLI de agente executado dentro de uma sessão real."""

    id: str
    label: str
    menu_label: str
    provider: str
    provider_label: str
    command: str

    def find_executable(self, path: str | None = None) -> str | None:
        """Retorna o caminho do executável no ``PATH`` ou ``None``."""
        return shutil.which(self.command, path=path)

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
    ),
    AgentSpec(
        id="claude",
        label="Claude Code",
        menu_label="Claude Code",
        provider="claude",
        provider_label="Anthropic",
        command="claude",
    ),
    AgentSpec(
        id="gemini",
        label="Gemini",
        menu_label="Gemini CLI",
        provider="gemini",
        provider_label="Google",
        command="gemini",
    ),
)

AGENTS_BY_ID: dict[str, AgentSpec] = {agent.id: agent for agent in AGENTS}


def provider_title(provider: str) -> str:
    titles = {
        "codex": "Codex (OpenAI)",
        "claude": "Claude Code (Anthropic)",
        "gemini": "Gemini (Google)",
    }
    return titles.get(provider, provider)
