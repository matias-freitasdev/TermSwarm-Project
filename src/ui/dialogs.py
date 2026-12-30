"""Diálogos modais do TermSwarm (confirmação de exclusão e erros)."""

from __future__ import annotations

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, Gtk, Pango  # noqa: E402

from terminal.cwd_tracker import format_cwd  # noqa: E402
from ui.icons import icon_pixbuf  # noqa: E402
from config.settings import get_setting, set_setting  # noqa: E402


def confirm_close_session(parent: Gtk.Window, session) -> bool:
    """Pede confirmação para encerrar ``session``.

    Retorna ``True`` somente se o usuário confirmar explicitamente.  O botão
    padrão é "Cancelar"; Escape e o fechamento da janela também cancelam.

    O diálogo respeita duas preferências:
    - ``confirm_terminal_deletion``: se ``False``, encerra diretamente sem diálogo.
    - ``dont_show_close_confirmation``: se ``True`, encerra diretamente sem diálogo
      (usuário escolheu "Não mostrar novamente").

    A opção "Não mostrar novamente" no diálogo só desativa a confirmação quando o
    usuário a marcar E confirmar o encerramento. Cancelar não altera a preferência.
    """

    # Verificar confirm_terminal_deletion primeiro: se False, encerra diretamente
    if not get_setting("confirm_terminal_deletion", True):
        from ui.main_window import MainWindow
        MainWindow.request_close_session_immediate(parent, session)
        return True

    # Verificar dont_show_close_confirmation: se True, encerra diretamente
    if get_setting("dont_show_close_confirmation", False):
        from ui.main_window import MainWindow
        MainWindow.request_close_session_immediate(parent, session)
        return True

    # Mostrar diálogo de confirmação
    dialog = Gtk.Dialog(
        title="Encerrar terminal?",
        transient_for=parent,
        modal=True,
        destroy_with_parent=True,
    )
    dialog.set_default_size(480, -1)
    dialog.set_resizable(False)
    dialog.get_style_context().add_class("confirm-dialog")

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
    box.set_border_width(22)
    box.get_style_context().add_class("dialog-content")
    dialog.get_content_area().pack_start(box, True, True, 0)

    # Título e mensagem
    title_label = Gtk.Label(label="Encerrar terminal?", xalign=0.0)
    title_label.get_style_context().add_class("dialog-title")
    title_label.set_markup("<b>Encerrar terminal?</b>")
    box.pack_start(title_label, False, False, 8)

    # Mensagem explicativa
    msg = Gtk.Label(
        label=(
            f"Os processos em execução no terminal {session.name} serão interrompidos. "
            "Os demais terminais continuarão ativos."
        ),
        xalign=0.0,
    )
    msg.get_style_context().add_class("dialog-body")
    msg.set_line_wrap(True)
    msg.set_max_width_chars(50)
    box.pack_start(msg, False, False, 6)

    # Identificação do CWD quando disponível
    if session.cwd and session.home:
        cwd_label = Gtk.Label(
            label=f"Diretório: {format_cwd(session.cwd, session.home)}",
            xalign=0.0,
        )
        cwd_label.get_style_context().add_class("dialog-cwd")
        cwd_label.set_ellipsize(Pango.EllipsizeMode.END)
        cwd_label.set_max_width_chars(45)
        box.pack_start(cwd_label, False, False, 6)

    # Checkbutton: Não mostrar novamente
    # Rastreia o estado, mas a preferência só é salva ao confirmar
    show_again = Gtk.CheckButton(label="Não mostrar novamente")
    show_again.get_style_context().add_class("dialog-check")
    
    # Load current setting - check if already disabled
    current_dont_show = get_setting("dont_show_close_confirmation", False)
    show_again.set_active(current_dont_show)
    box.pack_start(show_again, False, False, 10)

    # Botões
    buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    buttons.set_halign(Gtk.Align.END)
    buttons.set_margin_top(8)

    cancel_button = Gtk.Button(label="Cancelar")
    cancel_button.get_style_context().add_class("dialog-btn")
    cancel_button.set_can_default(True)
    cancel_button.connect("clicked", lambda *_: dialog.response(Gtk.ResponseType.CANCEL))

    delete_button = Gtk.Button(label="Encerrar terminal")
    delete_button.get_style_context().add_class("dialog-btn destructive")
    delete_button.connect("clicked", lambda *_: dialog.response(Gtk.ResponseType.APPLY))

    buttons.pack_start(cancel_button, False, False, 0)
    buttons.pack_start(delete_button, False, False, 0)
    box.pack_start(buttons, False, False, 0)

    # Variável para rastrear se o usuário marcou o checkbox
    _marked_dont_show = [False]  # usando lista para ser mutável no closure

    def on_toggle_active(_widget, *args):
        _marked_dont_show[0] = show_again.get_active()

    show_again.connect("toggled", on_toggle_active)

    def on_response(_widget, response):
        """Handle dialog response - only save preference on CONFIRM and check marked."""
        if response == Gtk.ResponseType.APPLY:
            # Usuário confirmou o encerramento
            if _marked_dont_show[0]:
                # Somente salvar a preferência se o usuário marcou E confirmou
                set_setting("dont_show_close_confirmation", True)
            # Se não marcou, manter a preferência atual (pode ser False ou True de antes)
        # Se cancelar (CANCELAR ou fechar), NÃO alterar a preferência
        dialog.destroy()

    dialog.connect("response", on_response)

    dialog.show_all()
    cancel_button.grab_default()
    cancel_button.grab_focus()
    try:
        response = dialog.run()
    finally:
        dialog.destroy()
    return response == Gtk.ResponseType.APPLY


def on_key_press(widget, event):
    """Handle Escape key to cancel."""
    from gi.repository import Gtk

    if event.keyval == Gtk.Key.Escape:
        widget.get_toplevel().response(Gtk.ResponseType.CANCEL)


def show_error(parent: Gtk.Window | None, title: str, message: str) -> None:
    """Exibe um erro de forma modal e discreta."""
    dialog = Gtk.MessageDialog(
        transient_for=parent,
        modal=True,
        message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.CLOSE,
        text=title,
    )
    dialog.format_secondary_text(message)
    dialog.get_style_context().add_class("confirm-dialog")
    try:
        dialog.run()
    finally:
        dialog.destroy()
