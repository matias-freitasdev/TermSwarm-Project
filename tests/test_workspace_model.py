"""Testes puros do modelo/persistência de workspace (Etapa 1).

Não requerem GTK/VTE: cobrem a conversão PaneTree <-> JSON, validação de
arquivos inválidos, índices, proporções, diretórios e gravação atômica.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from config.workspace import (
    MAX_LEAVES_PER_TAB,
    SCHEMA_VERSION,
    PaneSpec,
    SessionSpec,
    TabSpec,
    WorkspaceSnapshot,
    WorkspaceStorage,
    pane_spec_to_node,
    serialize_pane_tree,
    workspace_from_dict,
    workspace_to_dict,
)
from ui.pane_tree import HORIZONTAL, VERTICAL, PaneNode, PaneTree


def _sample_snapshot(tmp_path: Path) -> WorkspaceSnapshot:
    backend = str(tmp_path / "backend")
    logs = str(tmp_path / "logs")
    root = PaneSpec(
        kind="split",
        orientation=HORIZONTAL,
        ratio=0.7,
        children=[
            PaneSpec(kind="leaf", cwd=backend),
            PaneSpec(
                kind="split",
                orientation=VERTICAL,
                ratio=0.3,
                children=[
                    PaneSpec(kind="leaf", cwd=logs),
                    PaneSpec(kind="leaf", cwd=str(tmp_path)),
                ],
            ),
        ],
    )
    return WorkspaceSnapshot(
        version=SCHEMA_VERSION,
        active_session=1,
        sessions=[
            SessionSpec(
                name="Backend",
                agent="claude",
                active_tab=1,
                tabs=[
                    TabSpec(
                        title="Servidor",
                        custom_title=True,
                        active_pane=2,
                        tree=root,
                    ),
                    TabSpec(
                        title="Logs",
                        custom_title=False,
                        active_pane=0,
                        tree=PaneSpec(kind="leaf", cwd=logs),
                    ),
                ],
            ),
            SessionSpec(
                name="Frontend",
                agent=None,
                active_tab=0,
                tabs=[
                    TabSpec(
                        title="Frontend",
                        custom_title=False,
                        active_pane=0,
                        tree=PaneSpec(kind="leaf", cwd=str(tmp_path)),
                    )
                ],
            ),
        ],
    )


# --------------------------------------------------------------- PaneTree
def test_serialize_pane_tree_preserva_estrutura_proporcoes_e_cwds():
    tree = PaneTree("root")
    tree.split("root", "p1", HORIZONTAL)
    tree.split("p1", "p2", VERTICAL)
    tree.root.ratio = 0.75
    nested = next(c for c in tree.root.children if c.kind == "split")
    nested.ratio = 0.25
    tree.set_active("p2")
    cwds = {"root": "/a", "p1": "/b", "p2": "/c"}

    spec = serialize_pane_tree(tree, lambda token: cwds.get(token))
    assert spec.kind == "split"
    assert spec.orientation == HORIZONTAL
    assert spec.ratio == pytest.approx(0.75)
    assert [leaf.cwd for leaf in spec.leaves()] == ["/a", "/b", "/c"]

    node = pane_spec_to_node(spec, ["novo-root", "novo-p1", "novo-p2"])
    restored = PaneTree("placeholder")
    restored.install_structure(node, "novo-p2")
    assert restored.tokens() == ["novo-root", "novo-p1", "novo-p2"]
    assert restored.split_count() == 2
    assert restored.root.orientation == HORIZONTAL
    assert restored.root.ratio == pytest.approx(0.75)
    inner = next(c for c in restored.root.children if c.kind == "split")
    assert inner.orientation == VERTICAL
    assert inner.ratio == pytest.approx(0.25)
    assert restored.active_token == "novo-p2"
    # Parent pointers e nids reconstruídos.
    assert restored.root.parent is None
    assert all(child.parent is restored.root for child in restored.root.children)
    assert len({node.nid for node in [restored.root, *restored.root.children]}) == len(
        {restored.root.nid, *(child.nid for child in restored.root.children)}
    )


def test_install_structure_rejeita_estruturas_invalidas_e_preserva_anterior():
    tree = PaneTree("original")
    for bad in (
        PaneNode(kind="leaf", token=""),
        PaneNode(kind="leaf", token=None),
        PaneNode(kind="desconhecido"),
        PaneNode(
            kind="split",
            orientation="diagonal",
            children=[
                PaneNode(kind="leaf", token="x"),
                PaneNode(kind="leaf", token="y"),
            ],
        ),
        PaneNode(
            kind="split",
            orientation=HORIZONTAL,
            children=[PaneNode(kind="leaf", token="x")],
        ),
        PaneNode(
            kind="split",
            orientation=HORIZONTAL,
            children=[
                PaneNode(kind="leaf", token="dup"),
                PaneNode(kind="leaf", token="dup"),
            ],
        ),
    ):
        with pytest.raises(ValueError):
            tree.install_structure(bad)
        assert tree.tokens() == ["original"]

    tree.split("original", "segundo", HORIZONTAL)
    before_tokens = tree.tokens()
    before_root = tree.root
    with pytest.raises(ValueError):
        tree.install_structure(
            PaneNode(
                kind="split",
                orientation=HORIZONTAL,
                children=[
                    PaneNode(kind="leaf", token="dup"),
                    PaneNode(kind="leaf", token="dup"),
                ],
            )
        )
    assert tree.tokens() == before_tokens
    assert tree.root is before_root


# --------------------------------------------------------------- JSON
def test_workspace_to_dict_from_dict_roundtrip(tmp_path):
    snapshot = _sample_snapshot(tmp_path)
    data = workspace_to_dict(snapshot)
    assert data["version"] == SCHEMA_VERSION
    assert data["active_session"] == 1
    assert data["sessions"][0]["agent"] == "claude"
    assert data["sessions"][0]["tabs"][0]["tree"]["ratio"] == pytest.approx(0.7)

    restored = workspace_from_dict(json.loads(json.dumps(data)))
    assert restored == snapshot


@pytest.mark.parametrize(
    "payload",
    [
        None,
        [],
        "texto",
        42,
        {"version": 999, "sessions": []},
        {"version": True, "sessions": []},
        {"version": 1, "sessions": "nao-lista"},
    ],
)
def test_workspace_from_dict_rejeita_raiz_invalida(payload):
    assert workspace_from_dict(payload) is None


def test_workspace_from_dict_sanitiza_entradas(tmp_path):
    data = {
        "version": 1,
        "active_session": 999,
        "sessions": [
            "lixo",
            {
                "name": "  Backend\u0000  ",
                "agent": "  claude ",
                "active_tab": 99,
                "tabs": [
                    "lixo",
                    {
                        "title": "  Logs  ",
                        "custom_title": "sim",
                        "active_pane": 99,
                        "tree": {
                            "kind": "split",
                            "orientation": "diagonal",
                            "ratio": 0.5,
                            "children": [
                                {"kind": "leaf"},
                                {"kind": "leaf"},
                            ],
                        },
                    },
                    {
                        "title": "",
                        "custom_title": True,
                        "active_pane": -5,
                        "tree": {
                            "kind": "split",
                            "orientation": HORIZONTAL,
                            "ratio": 99,
                            "children": [
                                {"kind": "leaf", "cwd": "relativo"},
                                {"kind": "leaf", "cwd": str(tmp_path)},
                            ],
                        },
                    },
                ],
            },
        ],
    }
    snapshot = workspace_from_dict(data)
    assert snapshot is not None
    assert snapshot.active_session == 0
    assert len(snapshot.sessions) == 1
    session = snapshot.sessions[0]
    assert session.name == "Backend"
    assert session.agent == "claude"
    assert session.active_tab == 0
    assert len(session.tabs) == 1  # aba com orientação inválida foi ignorada
    tab = session.tabs[0]
    assert tab.title == "Aba 1"
    assert tab.custom_title is True
    assert tab.active_pane == 0
    assert tab.tree.ratio == pytest.approx(0.95)
    assert [leaf.cwd for leaf in tab.tree.leaves()] == [None, str(tmp_path)]


def test_workspace_from_dict_ignora_sessoes_sem_abas_validas(tmp_path):
    data = {
        "version": 1,
        "sessions": [
            {"name": "vazia", "tabs": []},
            {"name": "ruim", "tabs": [{"tree": {"kind": "split", "orientation": "x"}}]},
        ],
    }
    snapshot = workspace_from_dict(data)
    assert snapshot is not None
    assert snapshot.sessions == []


def test_workspace_from_dict_limita_excesso_de_folhas():
    def leaf():
        return {"kind": "leaf"}

    tree = leaf()
    for _ in range(MAX_LEAVES_PER_TAB + 2):
        tree = {
            "kind": "split",
            "orientation": HORIZONTAL,
            "ratio": 0.5,
            "children": [tree, leaf()],
        }
    data = {
        "version": 1,
        "sessions": [
            {"name": "x", "tabs": [{"title": "x", "tree": tree}]},
        ],
    }
    snapshot = workspace_from_dict(data)
    assert snapshot is not None
    assert snapshot.sessions == []


# --------------------------------------------------------------- storage
def test_storage_save_load_atomico_e_permissoes(tmp_path):
    path = tmp_path / "cfg" / "workspace.json"
    storage = WorkspaceStorage(path)
    assert storage.load() is None
    snapshot = _sample_snapshot(tmp_path)
    assert storage.save(snapshot) is True
    assert path.is_file()
    assert (os.stat(path).st_mode & 0o777) == 0o600
    # Não deixa temporários para trás.
    assert [p.name for p in path.parent.iterdir()] == ["workspace.json"]
    assert WorkspaceStorage(path).load() == snapshot


def test_storage_json_invalido_retorna_none_sem_corromper(tmp_path):
    path = tmp_path / "workspace.json"
    path.write_text("{invalido", encoding="utf-8")
    assert WorkspaceStorage(path).load() is None
    assert path.read_text(encoding="utf-8") == "{invalido"

    path.write_text(json.dumps({"version": 42, "sessions": []}), encoding="utf-8")
    assert WorkspaceStorage(path).load() is None
    assert path.read_text(encoding="utf-8") == json.dumps({"version": 42, "sessions": []})


def test_storage_falha_de_escrita_preserva_arquivo_anterior(tmp_path, monkeypatch):
    path = tmp_path / "workspace.json"
    storage = WorkspaceStorage(path)
    first = _sample_snapshot(tmp_path)
    assert storage.save(first) is True
    before = path.read_text(encoding="utf-8")

    def boom(*_args, **_kwargs):
        raise OSError("disco cheio")

    monkeypatch.setattr("config.workspace.os.replace", boom)
    assert storage.save(WorkspaceSnapshot()) is False
    assert path.read_text(encoding="utf-8") == before
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".workspace-")]


def test_storage_aceita_caminho_por_variavel_xdg(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    from config.workspace import default_workspace_path

    assert default_workspace_path() == tmp_path / "xdg" / "termswarm" / "workspace.json"
