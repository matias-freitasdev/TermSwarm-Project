"""Testes do modelo puro de abas internas (Etapa 2.1).

Não há GTK, VTE nem processos aqui: o TabManager apenas gerencia estado.
A criação/encerramento real de terminais é coberta nos testes de
integração das Etapas 2.2/2.3.
"""

from __future__ import annotations

import pytest

from terminal.tab_manager import AnchorTabProtected, Tab, TabManager


@pytest.fixture
def manager() -> TabManager:
    return TabManager()


@pytest.fixture
def anchored(manager: TabManager) -> tuple[TabManager, Tab]:
    anchor = manager.register_anchor("sess-1", "sess-1-root", "Terminal 1")
    return manager, anchor


# ------------------------------------------------------------- registro âncora
def test_register_anchor_creates_first_active_tab(manager):
    tab = manager.register_anchor("sess-1", "tok-1")

    assert isinstance(tab, Tab)
    assert tab.is_anchor is True
    assert tab.number == 1
    assert tab.title == "Aba 1"  # título padrão quando não informado
    assert tab.root_token == "tok-1"
    assert tab.session_token == "sess-1"
    assert manager.tabs_for("sess-1") == [tab]
    assert manager.active_tab_id("sess-1") == tab.id
    assert manager.active_tab("sess-1") is tab
    assert manager.tab_id_for_root("tok-1") == tab.id


def test_register_anchor_accepts_custom_title(manager):
    tab = manager.register_anchor("sess-1", "tok-1", "Claude Code")
    assert tab.title == "Claude Code"
    assert tab.custom_title is False  # título inicial não é "renomeação"


def test_register_anchor_is_idempotent(manager):
    first = manager.register_anchor("sess-1", "tok-1")
    second = manager.register_anchor("sess-1", "tok-1")
    assert second is first
    assert manager.count("sess-1") == 1


# ----------------------------------------------------------------- criar abas
def test_create_tabs_keeps_order_numbering_and_active(anchored):
    manager, anchor = anchored

    tab2 = manager.create_tab("sess-1", "root-2")
    tab3 = manager.create_tab("sess-1", "root-3", "Logs")

    assert [t.number for t in manager.tabs_for("sess-1")] == [1, 2, 3]
    assert [t.title for t in manager.tabs_for("sess-1")] == [
        "Terminal 1",
        "Aba 2",
        "Logs",
    ]
    assert [t.root_token for t in manager.tabs_for("sess-1")] == [
        "sess-1-root",
        "root-2",
        "root-3",
    ]
    # A aba recém-criada fica ativa.
    assert manager.active_tab_id("sess-1") == tab3.id
    assert tab2.is_anchor is False
    assert tab3.custom_title is False
    assert manager.tab_id_for_root("root-2") == tab2.id


def test_create_tab_without_anchor_raises(manager):
    with pytest.raises(KeyError):
        manager.create_tab("sess-inexistente", "root-x")


def test_create_tab_can_keep_current_active(anchored):
    manager, anchor = anchored
    tab2 = manager.create_tab("sess-1", "root-2", activate=False)
    assert manager.active_tab_id("sess-1") == anchor.id
    assert tab2 in manager.tabs_for("sess-1")


def test_tabs_for_returns_copy(anchored):
    manager, anchor = anchored
    manager.create_tab("sess-1", "root-2")
    snapshot = manager.tabs_for("sess-1")
    snapshot.clear()
    assert manager.count("sess-1") == 2


# ------------------------------------------------------------------- seleção
def test_set_active_and_unknown_tab(anchored):
    manager, anchor = anchored
    tab2 = manager.create_tab("sess-1", "root-2", activate=False)

    returned = manager.set_active(tab2.id)
    assert returned is tab2
    assert manager.active_tab("sess-1") is tab2

    with pytest.raises(KeyError):
        manager.set_active("tab-inexistente")


def test_cycle_next_and_previous_wrap(anchored):
    manager, anchor = anchored
    tab2 = manager.create_tab("sess-1", "root-2")
    tab3 = manager.create_tab("sess-1", "root-3")
    # ativa = tab3

    assert manager.select_next("sess-1") is anchor  # volta ao início
    assert manager.active_tab("sess-1") is anchor
    assert manager.select_next("sess-1") is tab2
    assert manager.select_previous("sess-1") is anchor
    # anterior no primeiro dá a volta para o último.
    assert manager.select_previous("sess-1") is tab3


# ----------------------------------------------------------------- renomeação
def test_rename_updates_title_and_marks_custom(anchored):
    manager, anchor = anchored
    renamed = manager.rename(anchor.id, "  Meu terminal  ")
    assert renamed.title == "Meu terminal"
    assert renamed.custom_title is True


@pytest.mark.parametrize("bad_title", ["", "   ", None])
def test_rename_rejects_empty_title(anchored, bad_title):
    manager, anchor = anchored
    with pytest.raises(ValueError):
        manager.rename(anchor.id, bad_title)


def test_rename_unknown_tab_raises(manager):
    with pytest.raises(KeyError):
        manager.rename("nao-existe", "x")


# --------------------------------------------------------------- fechar abas
def test_close_non_anchor_removes_and_activates_neighbor(anchored):
    manager, anchor = anchored
    tab2 = manager.create_tab("sess-1", "root-2")
    tab3 = manager.create_tab("sess-1", "root-3")  # ativa

    closed = manager.close_tab(tab3.id)
    assert closed is tab3
    assert manager.count("sess-1") == 2
    assert tab3.id not in {t.id for t in manager.tabs_for("sess-1")}
    assert manager.get(tab3.id) is None
    assert manager.tab_id_for_root("root-3") is None
    # Fechando a última (ativa), a vizinha anterior (tab2) assume.
    assert manager.active_tab_id("sess-1") == tab2.id


def test_close_middle_tab_activates_next(anchored):
    manager, anchor = anchored
    tab2 = manager.create_tab("sess-1", "root-2")
    tab3 = manager.create_tab("sess-1", "root-3")
    manager.set_active(tab2.id)

    manager.close_tab(tab2.id)
    # O próximo (tab3) ocupa o mesmo índice e vira ativo.
    assert manager.active_tab_id("sess-1") == tab3.id
    assert [t.id for t in manager.tabs_for("sess-1")] == [anchor.id, tab3.id]


def test_close_inactive_tab_keeps_active(anchored):
    manager, anchor = anchored
    tab2 = manager.create_tab("sess-1", "root-2")
    tab3 = manager.create_tab("sess-1", "root-3")  # ativa
    manager.set_active(tab3.id)

    manager.close_tab(tab2.id)
    assert manager.active_tab_id("sess-1") == tab3.id


def test_close_anchor_is_protected(anchored):
    manager, anchor = anchored
    with pytest.raises(AnchorTabProtected):
        manager.close_tab(anchor.id)
    assert manager.count("sess-1") == 1
    assert manager.active_tab_id("sess-1") == anchor.id


def test_close_unknown_tab_raises(manager):
    with pytest.raises(KeyError):
        manager.close_tab("nao-existe")


# ------------------------------------------------------------- fechar sessão
def test_close_session_removes_all_tabs_and_returns_them(anchored):
    manager, anchor = anchored
    tab2 = manager.create_tab("sess-1", "root-2")

    removed = manager.close_session("sess-1")
    assert {t.id for t in removed} == {anchor.id, tab2.id}
    assert manager.tabs_for("sess-1") == []
    assert manager.active_tab_id("sess-1") is None
    assert manager.get(anchor.id) is None
    assert manager.tab_id_for_root("sess-1-root") is None
    # Fechar de novo não levanta (sessão já ausente).
    assert manager.close_session("sess-1") == []


# ------------------------------------------------- múltiplas sessões e ids
def test_sessions_are_independent(manager):
    a1 = manager.register_anchor("sess-A", "root-A1")
    b1 = manager.register_anchor("sess-B", "root-B1")
    a2 = manager.create_tab("sess-A", "root-A2")
    b2 = manager.create_tab("sess-B", "root-B2")

    assert manager.count("sess-A") == 2
    assert manager.count("sess-B") == 2
    assert manager.active_tab_id("sess-A") == a2.id
    assert manager.active_tab_id("sess-B") == b2.id

    manager.rename(a1.id, "A principal")
    assert manager.get(b1.id).title == "Aba 1"  # não afeta B

    manager.close_tab(a2.id)
    assert manager.active_tab_id("sess-A") == a1.id
    assert manager.active_tab_id("sess-B") == b2.id  # B intacta


def test_tab_ids_are_unique_and_stable(manager):
    a1 = manager.register_anchor("sess-A", "root-A1")
    b1 = manager.register_anchor("sess-B", "root-B1")
    a2 = manager.create_tab("sess-A", "root-A2")

    ids = [a1.id, b1.id, a2.id]
    assert len(set(ids)) == 3
    # O id da aba usa o token da sessão e o número ordinal.
    assert a1.id == "sess-A-t1"
    assert a2.id == "sess-A-t2"
    assert b1.id == "sess-B-t1"
