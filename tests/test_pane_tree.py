"""Testes do modelo puro da árvore recursiva de painéis (Split Terminal).

Estes testes não dependem de GTK nem de processos: validam as regras de
divisão, identificação, foco e restauração ao fechar painéis — incluindo a
restrição de que cada ``Gtk.Paned`` possui apenas dois filhos.
"""

from __future__ import annotations

import pytest

from ui.pane_tree import HORIZONTAL, VERTICAL, PaneTree


def test_arvore_inicia_com_unica_folha_primaria():
    tree = PaneTree("sessao-1")
    assert tree.tokens() == ["sessao-1"]
    assert tree.leaf_count() == 1
    assert tree.split_count() == 0
    assert tree.max_depth() == 1
    assert tree.active_token == "sessao-1"
    assert tree.contains("sessao-1")
    assert not tree.contains("outro")


def test_split_horizontal_cria_no_com_dois_filhos_lado_a_lado():
    tree = PaneTree("p1")
    node = tree.split("p1", "p2", HORIZONTAL)

    assert node.kind == "split"
    assert node.orientation == HORIZONTAL
    # Gtk.Paned tem exatamente dois filhos diretos.
    assert len(node.children) == 2
    assert [c.token for c in node.children] == ["p1", "p2"]
    assert tree.leaf_count() == 2
    assert tree.split_count() == 1
    assert tree.tokens() == ["p1", "p2"]
    # O painel recém-criado passa a ser o ativo.
    assert tree.active_token == "p2"


def test_split_vertical_cria_no_empilhado():
    tree = PaneTree("p1")
    node = tree.split("p1", "p2", VERTICAL)
    assert node.orientation == VERTICAL
    assert [c.token for c in node.children] == ["p1", "p2"]


def test_criar_tres_paineis_dividindo_a_folha_ativa():
    tree = PaneTree("p1")
    tree.split("p1", "p2", HORIZONTAL)
    tree.split("p2", "p3", VERTICAL)

    assert tree.leaf_count() == 3
    assert tree.split_count() == 2
    assert tree.tokens() == ["p1", "p2", "p3"]
    # A segunda divisão aconteceu dentro do filho direito: árvore aninhada.
    root = tree.root
    assert root.kind == "split" and root.orientation == HORIZONTAL
    left, right = root.children
    assert left.token == "p1"
    assert right.kind == "split" and right.orientation == VERTICAL
    assert [c.token for c in right.children] == ["p2", "p3"]


def test_divisoes_aninhadas_em_qualquer_profundidade():
    tree = PaneTree("a")
    tree.split("a", "b", HORIZONTAL)
    tree.split("b", "c", VERTICAL)
    tree.split("c", "d", HORIZONTAL)

    assert tree.leaf_count() == 4
    assert tree.split_count() == 3
    assert tree.max_depth() == 4
    # Cada split intermediário continua binário.
    for leaf in tree.leaves():
        assert leaf.kind == "leaf"


def test_split_em_folha_especifica_mesmo_nao_sendo_ativa():
    tree = PaneTree("a")
    tree.split("a", "b", HORIZONTAL)  # ativo = b
    tree.split("a", "c", VERTICAL)    # divide a folha primária 'a'

    assert tree.tokens() == ["a", "c", "b"]
    # 'a' agora é um split vertical com a e c; 'b' permanece na outra ponta.
    root = tree.root
    assert root.orientation == HORIZONTAL
    assert root.children[0].kind == "split"
    assert [c.token for c in root.children[0].children] == ["a", "c"]
    assert root.children[1].token == "b"


def test_split_em_token_inexistente_dispara_erro():
    tree = PaneTree("a")
    with pytest.raises(KeyError):
        tree.split("fantasma", "b", HORIZONTAL)
    with pytest.raises(ValueError):
        tree.split("a", "b", "diagonal")


def test_ciclo_de_foco_proximo_e_anterior():
    tree = PaneTree("a")
    tree.split("a", "b", HORIZONTAL)
    tree.split("b", "c", VERTICAL)
    assert tree.active_token == "c"

    assert tree.cycle(1) == "a"
    assert tree.active_token == "a"
    assert tree.cycle(1) == "b"
    assert tree.cycle(1) == "c"
    # Volta ao início após o último.
    assert tree.cycle(1) == "a"
    # Navegação reversa.
    assert tree.cycle(-1) == "c"
    assert tree.cycle(-1) == "b"


def test_set_active_ignora_token_ausente():
    tree = PaneTree("a")
    tree.set_active("inexistente")
    assert tree.active_token == "a"
    tree.set_active(None)
    assert tree.active_token is None


def test_fechar_folha_colapsa_split_e_reparenta_irmao():
    tree = PaneTree("a")
    tree.split("a", "b", HORIZONTAL)

    surviving = tree.close("b")
    assert surviving == "a"
    assert tree.tokens() == ["a"]
    assert tree.leaf_count() == 1
    assert tree.split_count() == 0
    # A raiz volta a ser a folha primária (restauração do painel único).
    assert tree.root.kind == "leaf"
    assert tree.root.token == "a"
    assert tree.active_token == "a"


def test_fechar_folha_de_tres_paineis_preserva_os_demais():
    tree = PaneTree("a")
    tree.split("a", "b", HORIZONTAL)
    tree.split("b", "c", VERTICAL)

    # Fecha o painel do meio 'b': o split vertical colapsa e 'c' é
    # reparentado no lugar de 'b', ao lado de 'a'.
    surviving = tree.close("b")
    assert surviving == "c"
    assert tree.tokens() == ["a", "c"]
    assert tree.split_count() == 1
    root = tree.root
    assert root.kind == "split"
    assert [c.token for c in root.children] == ["a", "c"]


def test_fechar_painel_ativo_move_foco_para_sobrevivente():
    tree = PaneTree("a")
    tree.split("a", "b", HORIZONTAL)
    assert tree.active_token == "b"
    tree.close("b")
    assert tree.active_token == "a"


def test_fechar_folha_raiz_esvazia_arvore():
    tree = PaneTree("a")
    result = tree.close("a")
    assert result is None
    assert tree.root is None
    assert tree.tokens() == []
    assert tree.active_token is None


def test_fechar_token_ausente_nao_altera_arvore():
    tree = PaneTree("a")
    assert tree.close("fantasma") == "a"
    assert tree.tokens() == ["a"]
