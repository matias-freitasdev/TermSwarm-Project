"""Persistência do workspace (Etapa 1 — Restaurar Workspaces).

Este módulo guarda apenas **estado de organização** do ambiente de trabalho:
sessões principais (nome e tipo de agente), abas internas (título e aba
ativa), árvores de painéis (divisões, proporções e painel ativo) e o diretório
de trabalho inicial de cada terminal.

Nada aqui reinicia processos antigos nem executa comandos do histórico: ao
restaurar, o ``MainWindow`` cria terminais novos (com PTY/shell próprios) e,
quando configurado, reabre o agente correspondente usando o ``AgentRuntime``
existente.

O formato JSON espelha diretamente os modelos reais (:class:`PaneTree` e
:class:`TabManager`) em vez de duplicar uma segunda árvore/estado.  A leitura é
tolerante a arquivos inválidos e a gravação é atômica (temporário + fsync +
``os.replace``), como em :mod:`config.storage`.
"""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from config.storage import default_config_dir
from ui.pane_tree import HORIZONTAL, VERTICAL, PaneNode, PaneTree

log = logging.getLogger(__name__)

WORKSPACE_FILE_NAME = "workspace.json"
SCHEMA_VERSION = 1

MAX_SESSIONS = 64
MAX_TABS_PER_SESSION = 64
MAX_LEAVES_PER_TAB = 64
MAX_TREE_DEPTH = 32
MAX_TITLE_LENGTH = 256
MAX_NAME_LENGTH = 256
MAX_CWD_LENGTH = 4096
MAX_AGENT_ID_LENGTH = 64

MIN_RATIO = 0.05
MAX_RATIO = 0.95


# ------------------------------------------------------------------ modelos
@dataclass
class PaneSpec:
    """Nó serializável que espelha :class:`ui.pane_tree.PaneNode`."""

    kind: str = "leaf"  # "leaf" | "split"
    cwd: str | None = None
    orientation: str | None = None
    ratio: float = 0.5
    children: list["PaneSpec"] = field(default_factory=list)

    def leaves(self) -> list["PaneSpec"]:
        if self.kind == "leaf":
            return [self]
        result: list[PaneSpec] = []
        for child in self.children:
            result.extend(child.leaves())
        return result


@dataclass
class TabSpec:
    title: str = "Aba 1"
    custom_title: bool = False
    active_pane: int = 0
    tree: PaneSpec = field(default_factory=PaneSpec)


@dataclass
class SessionSpec:
    name: str = "Terminal 1"
    agent: str | None = None
    active_tab: int = 0
    tabs: list[TabSpec] = field(default_factory=list)


@dataclass
class WorkspaceSnapshot:
    version: int = SCHEMA_VERSION
    active_session: int = 0
    sessions: list[SessionSpec] = field(default_factory=list)


# ------------------------------------------------------------- sanitização
def _clean_text(
    value: Any,
    default: str,
    max_length: int,
) -> str:
    if not isinstance(value, str):
        return default
    cleaned = "".join(
        ch for ch in value if ch >= " " and ch != "\x7f"
    ).strip()
    if not cleaned:
        return default
    return cleaned[:max_length]


def _clean_optional_text(
    value: Any,
    max_length: int,
) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = "".join(
        ch for ch in value if ch >= " " and ch != "\x7f"
    ).strip()
    if not cleaned:
        return None
    return cleaned[:max_length]


def _clean_cwd(value: Any) -> str | None:
    cleaned = _clean_optional_text(value, MAX_CWD_LENGTH)
    if cleaned is None:
        return None
    # Só aceita caminhos absolutos: relativos/ambíguos caem no diretório seguro.
    if not os.path.isabs(cleaned):
        return None
    return cleaned


def _clean_agent_id(value: Any) -> str | None:
    cleaned = _clean_optional_text(value, MAX_AGENT_ID_LENGTH)
    if cleaned is None:
        return None
    if any(ch.isspace() for ch in cleaned):
        return None
    return cleaned


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    return default


def _as_index(value: Any, length: int, default: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return default if 0 <= default < length else 0
    if length <= 0:
        return 0
    return max(0, min(length - 1, value))


def _as_ratio(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.5
    number = float(value)
    if not math.isfinite(number):
        return 0.5
    return max(MIN_RATIO, min(MAX_RATIO, number))


# ---------------------------------------------------------- conversão árvore
def serialize_pane_tree(
    tree: PaneTree,
    cwd_for_token: Callable[[str], str | None],
) -> PaneSpec:
    """Converte a ``PaneTree`` real em :class:`PaneSpec` (ordem preservada)."""

    def convert(node: PaneNode) -> PaneSpec:
        if node.kind == "leaf":
            token = node.token or ""
            return PaneSpec(kind="leaf", cwd=_clean_cwd(cwd_for_token(token)))
        orientation = (
            node.orientation
            if node.orientation in (HORIZONTAL, VERTICAL)
            else VERTICAL
        )
        children = [convert(child) for child in node.children[:2]]
        if len(children) != 2:
            # Nó split sempre tem dois filhos; defensivo contra modelo corrompido.
            if children:
                return children[0]
            return PaneSpec(kind="leaf")
        return PaneSpec(
            kind="split",
            orientation=orientation,
            ratio=_as_ratio(node.ratio),
            children=children,
        )

    if tree is None or tree.root is None:
        return PaneSpec(kind="leaf")
    return convert(tree.root)


def pane_spec_to_node(spec: PaneSpec, tokens: Iterable[str]) -> PaneNode:
    """Reconstrói um ``PaneNode`` usando os tokens novos, na ordem das folhas."""
    iterator = iter(tokens)

    def build(node_spec: PaneSpec) -> PaneNode:
        if node_spec.kind == "leaf":
            try:
                token = next(iterator)
            except StopIteration as exc:
                raise ValueError("tokens insuficientes para a árvore") from exc
            return PaneNode(kind="leaf", token=token)
        if len(node_spec.children) != 2:
            raise ValueError("nó split precisa de exatamente dois filhos")
        children = [build(child) for child in node_spec.children]
        return PaneNode(
            kind="split",
            orientation=node_spec.orientation,
            ratio=node_spec.ratio,
            children=children,
        )

    root = build(spec)
    try:
        next(iterator)
    except StopIteration:
        return root
    raise ValueError("tokens sobrando para a árvore")


# ------------------------------------------------------- JSON / validação
def workspace_to_dict(snapshot: WorkspaceSnapshot) -> dict[str, Any]:
    """Representação JSON pura de um :class:`WorkspaceSnapshot`."""

    def pane_to_dict(spec: PaneSpec) -> dict[str, Any]:
        if spec.kind == "leaf":
            return {"kind": "leaf", "cwd": spec.cwd}
        return {
            "kind": "split",
            "orientation": spec.orientation
            if spec.orientation in (HORIZONTAL, VERTICAL)
            else VERTICAL,
            "ratio": round(_as_ratio(spec.ratio), 4),
            "children": [pane_to_dict(child) for child in spec.children[:2]],
        }

    sessions: list[dict[str, Any]] = []
    for session in snapshot.sessions:
        tabs = []
        for tab in session.tabs:
            tabs.append(
                {
                    "title": tab.title,
                    "custom_title": bool(tab.custom_title),
                    "active_pane": int(tab.active_pane),
                    "tree": pane_to_dict(tab.tree),
                }
            )
        sessions.append(
            {
                "name": session.name,
                "agent": session.agent,
                "active_tab": int(session.active_tab),
                "tabs": tabs,
            }
        )
    return {
        "version": SCHEMA_VERSION,
        "active_session": int(snapshot.active_session),
        "sessions": sessions,
    }


def _parse_pane(data: Any, depth: int = 0) -> PaneSpec | None:
    if depth > MAX_TREE_DEPTH or not isinstance(data, Mapping):
        return None
    kind = data.get("kind")
    if kind == "leaf":
        return PaneSpec(kind="leaf", cwd=_clean_cwd(data.get("cwd")))
    if kind != "split":
        return None
    orientation = data.get("orientation")
    if orientation not in (HORIZONTAL, VERTICAL):
        return None
    raw_children = data.get("children")
    if not isinstance(raw_children, list) or len(raw_children) != 2:
        return None
    left = _parse_pane(raw_children[0], depth + 1)
    right = _parse_pane(raw_children[1], depth + 1)
    if left is None or right is None:
        return None
    spec = PaneSpec(
        kind="split",
        orientation=orientation,
        ratio=_as_ratio(data.get("ratio")),
        children=[left, right],
    )
    if len(spec.leaves()) > MAX_LEAVES_PER_TAB:
        return None
    return spec


def workspace_from_dict(data: Any) -> WorkspaceSnapshot | None:
    """Lê e sanitiza o dicionário JSON; retorna ``None`` se inválido."""
    if not isinstance(data, Mapping):
        return None
    version = data.get("version", SCHEMA_VERSION)
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        return None
    raw_sessions = data.get("sessions", [])
    if not isinstance(raw_sessions, list):
        return None

    sessions: list[SessionSpec] = []
    for raw_session in raw_sessions[:MAX_SESSIONS]:
        if not isinstance(raw_session, Mapping):
            continue
        raw_tabs = raw_session.get("tabs")
        if not isinstance(raw_tabs, list):
            continue
        tabs: list[TabSpec] = []
        for raw_tab in raw_tabs[:MAX_TABS_PER_SESSION]:
            if not isinstance(raw_tab, Mapping):
                continue
            tree = _parse_pane(raw_tab.get("tree"))
            if tree is None:
                continue
            leaves = tree.leaves()
            if not leaves or len(leaves) > MAX_LEAVES_PER_TAB:
                continue
            title = _clean_text(
                raw_tab.get("title"),
                f"Aba {len(tabs) + 1}",
                MAX_TITLE_LENGTH,
            )
            tabs.append(
                TabSpec(
                    title=title,
                    custom_title=_as_bool(raw_tab.get("custom_title"), False),
                    active_pane=_as_index(
                        raw_tab.get("active_pane"), len(leaves), 0
                    ),
                    tree=tree,
                )
            )
        if not tabs:
            continue
        sessions.append(
            SessionSpec(
                name=_clean_text(
                    raw_session.get("name"),
                    f"Terminal {len(sessions) + 1}",
                    MAX_NAME_LENGTH,
                ),
                agent=_clean_agent_id(raw_session.get("agent")),
                active_tab=_as_index(
                    raw_session.get("active_tab"), len(tabs), 0
                ),
                tabs=tabs,
            )
        )

    return WorkspaceSnapshot(
        version=SCHEMA_VERSION,
        active_session=_as_index(
            data.get("active_session"), len(sessions), 0
        ),
        sessions=sessions,
    )


# --------------------------------------------------------------- armazenamento
def default_workspace_path(env: Mapping[str, str] | None = None) -> Path:
    """Caminho padrão: ``~/.config/termswarm/workspace.json`` (XDG)."""
    return default_config_dir(env) / WORKSPACE_FILE_NAME


class WorkspaceStorage:
    """Leitura e gravação atômica do estado do workspace."""

    def __init__(self, path: os.PathLike[str] | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_workspace_path()

    def load(self) -> WorkspaceSnapshot | None:
        """Carrega o workspace; ausência/JSON inválido resulta em ``None``."""
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except OSError as exc:
            log.warning("Não foi possível ler workspace %s: %s", self.path, exc)
            return None
        try:
            data = json.loads(raw)
        except (ValueError, TypeError) as exc:
            log.warning("Arquivo de workspace inválido (%s); ignorando.", exc)
            return None
        snapshot = workspace_from_dict(data)
        if snapshot is None:
            log.warning("Estrutura de workspace inválida em %s; ignorando.", self.path)
        return snapshot

    def save(self, snapshot: WorkspaceSnapshot) -> bool:
        """Grava o workspace atomicamente. Retorna ``True`` em caso de sucesso."""
        try:
            payload = (
                json.dumps(
                    workspace_to_dict(snapshot),
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n"
            )
        except (TypeError, ValueError) as exc:
            log.warning("Não foi possível serializar o workspace: %s", exc)
            return False

        tmp_name: str | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".workspace-",
                suffix=".tmp",
                dir=str(self.path.parent),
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
            log.warning("Não foi possível gravar workspace %s: %s", self.path, exc)
            return False
        finally:
            if tmp_name is not None:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
