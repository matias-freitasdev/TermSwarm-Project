"""Widget que renderiza uma :class:`PaneTree` como Paned recursivos do GTK.

Cada nó ``split`` vira um ``Gtk.Paned`` (que só tem dois filhos) e cada folha
hospeda o ``TerminalPage`` já existente da sessão correspondente — o mesmo
widget VTE é *reparentado*, nunca recriado, preservando processo, histórico e
PTY.

O ``SplitView`` não cria nem destrói sessões/processos: isso é
responsabilidade do :class:`terminal.panel_manager.PanelManager` e da
:class:`ui.main_window.MainWindow`.  Ele apenas organiza os widgets e reflete
o foco visual.
"""

from __future__ import annotations

import logging
from typing import Callable, Optional

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GLib, Gtk  # noqa: E402

from ui.pane_tree import HORIZONTAL, PaneNode, PaneTree  # noqa: E402

log = logging.getLogger(__name__)


class SplitView(Gtk.Box):
    """Área de terminal dividida em painéis para uma sessão principal."""

    def __init__(
        self,
        primary_token: str,
        page_provider: Callable[[str], object],
        on_close_request: Callable[[str], None],
        on_focus_change: Optional[Callable[[str], None]] = None,
        on_layout_change: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.get_style_context().add_class("split-workspace")
        self.primary_token = primary_token
        self._page_provider = page_provider
        self._on_close_request = on_close_request
        self._on_focus_change = on_focus_change
        self._on_layout_change = on_layout_change

        self.tree = PaneTree(primary_token)
        # token -> frame externo (para alternar a classe de painel ativo)
        self._frames: dict[str, Gtk.Widget] = {}
        # terminais aos quais já conectamos focus-in (evita handler duplicado
        # a cada rebuild, pois o VTE sobrevive às reconstruções da árvore)
        self._focus_bound: set[object] = set()
        # nid -> (Paned, PaneNode) para restaurar proporções após rebuild
        self._paned_nodes: dict[int, tuple[Gtk.Paned, PaneNode]] = {}
        self._build_generation = 0
        self._ratios_pending = True
        self._ratio_idle_source = 0
        self.connect("size-allocate", self._on_split_size_allocate)

        # ------------------------------------------------- zoom de painel
        # O zoom é apenas apresentação: ``zoomed_token`` indica qual folha está
        # temporariamente maximizada; a PaneTree e suas proporções permanecem
        # intactas.  O stage é um contêiner temporário que hospeda a *mesma*
        # TerminalPage (apenas reparentada), sem recriar terminais/PTYs.
        self.zoomed_token: Optional[str] = None
        self._zoom_stage: Optional[Gtk.Widget] = None
        self._zoom_host: Optional[Gtk.Box] = None
        self._zoom_return_parent: Optional[Gtk.Widget] = None
        self._zoom_focus_source = 0
        self._normal_root: Optional[Gtk.Widget] = None
        self.connect("destroy", self._on_split_view_destroy)

        self.rebuild()

    def _on_split_view_destroy(self, _widget) -> None:
        # Cancela qualquer foco adiado para não tocar em widgets destruídos.
        if self._zoom_focus_source:
            GLib.source_remove(self._zoom_focus_source)
            self._zoom_focus_source = 0

    # ------------------------------------------------------------- construção
    def rebuild(self) -> None:
        """Reconstrói a árvore de widgets a partir do modelo.

        As páginas (TerminalPage) são apenas reparentadas; antes de destruir
        os frames antigos, todas as páginas sobreviventes são removidas deles.
        """
        self._build_generation += 1
        generation = self._build_generation

        # Um rebuild pode ocorrer com zoom ativo (ex.: o shell de outro painel
        # encerra em segundo plano).  Lembramos o token para reapresentar o
        # zoom depois de reconstruir os frames; se o painel zoomado foi
        # removido, o zoom é simplesmente descartado.
        rezoom_token = self.zoomed_token

        # 1) Solta as páginas que continuam na árvore dos pais antigos
        #    (incluindo o Gtk.Stack na primeira divisão).
        for token in self.tree.tokens():
            page = self._page_provider(token)
            if page is None:
                continue
            parent = page.get_parent()
            if parent is not None:
                try:
                    parent.remove(page)
                except Exception:  # pragma: no cover - defesa contra pai inválido
                    log.debug("Falha ao desanexar página %s", token, exc_info=True)

        # 2) Destrói a árvore de widgets anterior (sem páginas sobreviventes).
        #    O stage de zoom é um filho temporário e é destruído junto; apenas
        #    os refs precisam ser anulados para não apontar para widgets mortos.
        self._zoom_stage = None
        self._zoom_host = None
        self._zoom_return_parent = None
        self._normal_root = None
        for child in self.get_children():
            child.destroy()
        self._frames.clear()
        self._paned_nodes.clear()

        # 3) Constrói a árvore nova.
        root_widget = None
        if self.tree.root is not None:
            root_widget = self._build_node(self.tree.root)
            self.pack_start(root_widget, True, True, 0)
        self._normal_root = root_widget

        self.show_all()
        active = self.tree.active_token or self.primary_token
        self._set_active(active)

        # 4) Restaura proporções dos separadores quando houver alocação
        #    (inclusive ao mapear uma aba que estava oculta na restauração).
        self._ratios_pending = True
        self._schedule_ratio_apply()

        # 5) Reaplica o zoom se o painel ampliado sobreviveu ao rebuild.
        if rezoom_token is not None and self.tree.contains(rezoom_token):
            self.zoomed_token = rezoom_token
            self._enter_zoom(rezoom_token)
        else:
            self.zoomed_token = None

    def _build_node(self, node: PaneNode) -> Gtk.Widget:
        if node.kind == "leaf":
            return self._build_leaf(node.token or "")

        orientation = (
            Gtk.Orientation.HORIZONTAL
            if node.orientation == HORIZONTAL
            else Gtk.Orientation.VERTICAL
        )
        paned = Gtk.Paned(orientation=orientation)
        paned.get_style_context().add_class("split-paned")
        paned.get_style_context().add_class(
            "split-paned-h" if node.orientation == HORIZONTAL else "split-paned-v"
        )
        first = self._build_node(node.children[0])
        second = self._build_node(node.children[1])
        paned.pack1(first, resize=True, shrink=False)
        paned.pack2(second, resize=True, shrink=False)
        self._paned_nodes[node.nid] = (paned, node)
        paned.connect("notify::position", self._on_paned_position, node)
        paned.connect("size-allocate", self._on_split_size_allocate)
        return paned

    def _build_leaf(self, token: str) -> Gtk.Widget:
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        frame.get_style_context().add_class("pane-leaf")

        page = self._page_provider(token)
        is_auxiliary = token != self.primary_token

        if is_auxiliary:
            wrapper = Gtk.Overlay()
            if page is not None:
                wrapper.add(page)
            close_button = Gtk.Button(label="✕")
            close_button.set_can_focus(False)
            close_button.set_relief(Gtk.ReliefStyle.NONE)
            close_button.set_halign(Gtk.Align.END)
            close_button.set_valign(Gtk.Align.START)
            close_button.set_margin_top(6)
            # Afasta da scrollbar vertical (~6px) já presente no TerminalPage.
            close_button.set_margin_end(12)
            close_button.get_style_context().add_class("pane-close")
            close_button.set_tooltip_text("Fechar este painel")
            close_button.connect(
                "clicked", lambda _btn, t=token: self._on_close_request(t)
            )
            wrapper.add_overlay(close_button)
            frame.pack_start(wrapper, True, True, 0)
        elif page is not None:
            frame.pack_start(page, True, True, 0)
        else:  # pragma: no cover - defensivo
            placeholder = Gtk.Label(label="Terminal indisponível")
            frame.pack_start(placeholder, True, True, 0)

        if page is not None:
            terminal = getattr(page, "terminal", None)
            if terminal is not None and terminal not in self._focus_bound:
                self._focus_bound.add(terminal)
                terminal.connect(
                    "focus-in-event", self._on_terminal_focus, token
                )

        self._frames[token] = frame
        return frame

    # --------------------------------------------------------------- foco
    def _on_terminal_focus(self, _terminal, _event, token: str) -> bool:
        self._set_active(token)
        return False

    def _set_active(self, token: Optional[str]) -> None:
        if token is None:
            return
        self.tree.set_active(token)
        for leaf_token, frame in self._frames.items():
            context = frame.get_style_context()
            if leaf_token == token:
                context.add_class("pane-active")
            else:
                context.remove_class("pane-active")
        if self._on_focus_change is not None:
            try:
                self._on_focus_change(token)
            except Exception:  # pragma: no cover
                log.exception("Falha no callback de foco do painel")

    @property
    def active_token(self) -> Optional[str]:
        return self.tree.active_token

    def focus_token(self, token: str) -> None:
        self._set_active(token)
        page = self._page_provider(token)
        if page is not None and hasattr(page, "focus_terminal"):
            page.focus_terminal()

    def focus_delta(self, delta: int) -> Optional[str]:
        token = self.tree.cycle(delta)
        if token is not None:
            self.focus_token(token)
        return token

    # ------------------------------------------------------------ operações
    def split_leaf(
        self, target_token: str, new_token: str, orientation: str
    ) -> str:
        if not self.tree.contains(target_token):
            target_token = self.primary_token
        self.tree.split(target_token, new_token, orientation)
        self.rebuild()
        GLib.idle_add(self._focus_new, new_token)
        return new_token

    def _focus_new(self, token: str) -> bool:
        if self.tree.contains(token):
            self.focus_token(token)
        return False

    def restore_tree(self, root: PaneNode, active_token: Optional[str] = None) -> None:
        """Instala uma árvore restaurada (com proporções) e reconstrói os widgets."""
        self.tree.install_structure(root, active_token)
        self.rebuild()

    def close_leaf(self, token: str) -> bool:
        """Remove a folha e reconstrói.

        Retorna ``True`` se o workspace colapsou para apenas a folha primária
        (caso em que a janela deve devolver a página ao ``Gtk.Stack``).
        """
        self.tree.close(token)
        self.rebuild()
        tokens = self.tree.tokens()
        return len(tokens) == 1 and tokens[0] == self.primary_token

    def has_aux_panels(self) -> bool:
        return any(token != self.primary_token for token in self.tree.tokens())

    # -------------------------------------------------------- zoom de painel
    def is_zoomed(self) -> bool:
        """``True`` quando um painel desta aba está temporariamente maximizado."""
        return self.zoomed_token is not None and self._zoom_stage is not None

    def zoom_token(self, token: str) -> bool:
        """Maximiza ``token`` temporariamente.

        A árvore PaneTree, os Paned e suas proporções não são alterados: a
        própria TerminalPage é apenas reparentada para uma camada temporária
        que ocupa toda a área do SplitView.
        """
        if self.zoomed_token is not None:
            return False
        if not token or not self.tree.contains(token):
            return False
        if self.tree.leaf_count() <= 1:
            # Painel único: nenhuma mudança visual/estrutural necessária.
            return False
        self.zoomed_token = token
        self._enter_zoom(token)
        return True

    def restore_zoom(self) -> bool:
        """Restaura a apresentação original (mesma árvore/proporções)."""
        token = self.zoomed_token
        if token is None:
            return False
        self._leave_zoom(token)
        self.zoomed_token = None
        # Devolve o foco ao painel restaurado (a página/terminal é a mesma).
        if self.tree.contains(token):
            if self._zoom_focus_source:
                GLib.source_remove(self._zoom_focus_source)
            self._zoom_focus_source = GLib.idle_add(self._focus_zoom_target, token)
        return True

    def toggle_zoom(self, token: Optional[str] = None) -> bool:
        """Alterna zoom no painel ativo ou em ``token``.

        Retorna o novo estado (``True`` = zoom ativo).
        """
        if self.zoomed_token is not None:
            self.restore_zoom()
            return False
        target = token or self.tree.active_token or self.primary_token
        return self.zoom_token(target)

    def _enter_zoom(self, token: str) -> None:
        page = self._page_provider(token)
        if page is None:
            # Sem página não há como ampliar; não deixa estado preso.
            self.zoomed_token = None
            return

        # Guarda o contêiner original (frame ou overlay do painel auxiliar)
        # para devolver a página exatamente ao seu lugar na restauração.
        self._zoom_return_parent = page.get_parent()

        stage = Gtk.Overlay()
        stage.get_style_context().add_class("pane-zoom-stage")
        stage.set_hexpand(True)
        stage.set_vexpand(True)

        host = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        host.get_style_context().add_class("pane-zoom-host")
        host.set_hexpand(True)
        host.set_vexpand(True)
        stage.add(host)

        # Reparenta a MESMA página (o VTE/PTY/processo não é recriado).
        parent = page.get_parent()
        if parent is not None and parent is not host:
            try:
                parent.remove(page)
            except Exception:  # pragma: no cover
                log.debug("Falha ao desanexar página no zoom", exc_info=True)
        host.pack_start(page, True, True, 0)

        chip = self._build_zoom_chip()
        chip.set_halign(Gtk.Align.END)
        chip.set_valign(Gtk.Align.START)
        chip.set_margin_top(8)
        # Afasta da scrollbar vertical interna da TerminalPage.
        chip.set_margin_end(14)
        stage.add_overlay(chip)

        self._zoom_stage = stage
        self._zoom_host = host
        self.pack_start(stage, True, True, 0)

        if self._normal_root is not None:
            self._normal_root.hide()
        stage.show_all()
        page.show_all()

        self.get_style_context().add_class("pane-zoomed")
        self._set_active(token)
        if self._zoom_focus_source:
            GLib.source_remove(self._zoom_focus_source)
        self._zoom_focus_source = GLib.idle_add(self._focus_zoom_target, token)

    def _leave_zoom(self, token: str) -> None:
        page = self._page_provider(token)
        host = self._zoom_host
        return_parent = self._zoom_return_parent

        if page is not None:
            current_parent = page.get_parent()
            if current_parent is not None:
                try:
                    current_parent.remove(page)
                except Exception:  # pragma: no cover
                    log.debug("Falha ao soltar página do stage no restauro", exc_info=True)
            if return_parent is not None:
                # O pai original permanece vivo no caminho sem rebuild.
                try:
                    if isinstance(return_parent, Gtk.Overlay):
                        return_parent.add(page)
                    else:
                        return_parent.pack_start(page, True, True, 0)
                except Exception:  # pragma: no cover - pai destruído: o rebuild
                    # posterior recoloca a página no frame correto.
                    log.debug("Pai original indisponível no restauro do zoom", exc_info=True)

        if self._zoom_stage is not None:
            try:
                self._zoom_stage.destroy()
            except Exception:  # pragma: no cover
                log.debug("Falha ao destruir stage de zoom", exc_info=True)
        self._zoom_stage = None
        self._zoom_host = None
        self._zoom_return_parent = None

        if self._normal_root is not None:
            self._normal_root.show_all()
        self.get_style_context().remove_class("pane-zoomed")

    def _focus_zoom_target(self, token: str) -> bool:
        self._zoom_focus_source = 0
        if self.zoomed_token != token:
            return False
        if self.tree.contains(token):
            self.focus_token(token)
        return False

    def _build_zoom_chip(self) -> Gtk.Widget:
        """Indicador flutuante discreto com ação visual de restaurar."""
        chip = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        chip.get_style_context().add_class("pane-zoom-chip")

        dot = Gtk.Label(label="●")
        dot.get_style_context().add_class("pane-zoom-dot")
        chip.pack_start(dot, False, False, 0)

        label = Gtk.Label(label="Painel maximizado")
        label.get_style_context().add_class("pane-zoom-label")
        chip.pack_start(label, False, False, 0)

        restore_button = Gtk.Button(label="Restaurar painéis")
        restore_button.set_can_focus(False)
        restore_button.set_relief(Gtk.ReliefStyle.NONE)
        restore_button.get_style_context().add_class("pane-zoom-restore")
        restore_button.set_tooltip_text(
            "Restaurar a divisão original (Ctrl+Shift+M)"
        )
        restore_button.connect("clicked", lambda _btn: self.restore_zoom())
        chip.pack_start(restore_button, False, False, 0)

        chip.show_all()
        return chip

    # ----------------------------------------------------------- proporções
    def apply_ratios(self) -> None:
        """Reaplica as proporções do modelo quando o workspace é exibido."""
        self._ratios_pending = True
        self._schedule_ratio_apply()

    def _schedule_ratio_apply(self) -> None:
        if self._ratio_idle_source:
            GLib.source_remove(self._ratio_idle_source)
            self._ratio_idle_source = 0
        generation = self._build_generation
        self._ratio_idle_source = GLib.idle_add(self._apply_ratios, generation)

    def _on_split_size_allocate(self, _widget, _allocation) -> None:
        if self._ratios_pending:
            self._schedule_ratio_apply()

    def _on_paned_position(self, paned: Gtk.Paned, _pspec, node: PaneNode) -> None:
        # Durante a restauração de proporções, posições transitórias do
        # Gtk.Paned não devem sobrescrever o ratio restaurado.
        if self._ratios_pending:
            return
        try:
            if node.orientation == HORIZONTAL:
                total = paned.get_allocated_width()
            else:
                total = paned.get_allocated_height()
            if total > 1:
                previous = node.ratio
                node.ratio = max(0.05, min(0.95, paned.get_position() / total))
                if (
                    abs(node.ratio - previous) > 0.0001
                    and self._on_layout_change is not None
                ):
                    try:
                        self._on_layout_change()
                    except Exception:  # pragma: no cover - persistência opcional
                        log.debug("Falha ao notificar mudança de layout", exc_info=True)
        except Exception:  # pragma: no cover - apenas estética
            pass

    def _apply_ratios(self, generation: int) -> bool:
        self._ratio_idle_source = 0
        if generation != self._build_generation or not self._ratios_pending:
            return False
        all_ready = True
        for paned, node in self._paned_nodes.values():
            try:
                if node.orientation == HORIZONTAL:
                    total = paned.get_allocated_width()
                else:
                    total = paned.get_allocated_height()
                if total > 1:
                    target = int(total * node.ratio)
                    if abs(paned.get_position() - target) > 1:
                        paned.set_position(target)
                else:
                    all_ready = False
            except Exception:  # pragma: no cover
                pass
        if all_ready:
            self._ratios_pending = False
        return False
