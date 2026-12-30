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

    Se a preferência ``dont_show_close_confirmation`` estiver ativada,
    a sessão é excluída diretamente sem mostrar o diálogo.
    """

    # Verificar se a confirmação está desativada
    if get_setting("dont_show_close_confirmation", False):
        # Excluir diretamente sem confirmação - emitir signal e fechar
        from ui.main_window import MainWindow
        from ui.session_item import SessionItem

        # Encontrar a sessão na lista e excluí-la
        dialog = Gtk.Dialog(
            title="Excluir sessão",
            transient_for=parent,
            modal=True,
            destroy_with_parent=True,
        )
        dialog.set_default_size(300, -1)
        dialog.set_resizable(False)
        dialog.get_style_context().add_class("confirm-dialog")

        header = Gtk.HeaderBar(show_close_button=True, title="Excluir sessão")
        header.get_style_context().add_class("dialog-header")
        dialog.set_titlebar(header)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_border_width(12)
        box.get_style_context().add_class("dialog-content")
        dialog.get_content_area().pack_start(box, True, True, 0)

        label = Gtk.Label(
            label=(
                "Tem certeza que deseja excluir a sessão "
                f"{session.name}?"
            ),
            xalign=0.0,
        )
        label.get_style_context().add_class("dialog-title")
        box.pack_start(label, True, True, 0)

        dialog.connect("response", lambda d, r: (dialog.destroy(), None))
        dialog.show_all()
        dialog.run()
        return True

    dialog = Gtk.Dialog(
        title="Encerrar terminal",
        transient_for=parent,
        modal=True,
        destroy_with_parent=True,
    )
    dialog.set_default_size(480, -1)
    dialog.set_resizable(False)
    dialog.get_style_context().add_class("confirm-dialog")

    header = Gtk.HeaderBar(show_close_button=True, title="Encerrar terminal")
    header.get_style_context().add_class("dialog-header")
    dialog.set_titlebar(header)

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
    box.set_border_width(22)
    box.get_style_context().add_class("dialog-content")
    dialog.get_content_area().pack_start(box, True, True, 0)

    # Cabeçalho: ícone de lixeira + "Encerrar Terminal N? + diretório.
    top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)

    badge = Gtk.Box()
    badge.get_style_context().add_class("dialog-badge")
    badge.set_valign(Gtk.Align.START)
    badge_icon = Gtk.Image.new_from_pixbuf(icon_pixbuf("trash-danger", 24))
    badge_icon.set_halign(Gtk.Align.CENTER)
    badge_icon.set_valign(Gtk.Align.CENTER)
    badge.pack_start(badge_icon, True, True, 0)
    top.pack_start(badge, False, False, 0)

    titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
    titles.set_hexpand(True)
    title_label = Gtk.Label(label=f"Encerrar {session.name}?", xalign=0.0)
    title_label.get_style_context().add_class("dialog-title")
    title_label.set_line_wrap(True)
    title_label.set_max_width_chars(38)
    cwd_label = Gtk.Label(
        label=format_cwd(session.cwd, session.home), xalign=0.0
    )
    cwd_label.get_style_context().add_class("dialog-cwd")
    cwd_label.set_ellipsize(Pango.EllipsizeMode.END)
    cwd_label.set_max_width_chars(40)
    cwd_label.set_tooltip_text(session.cwd)
    titles.pack_start(title_label, False, False, 0)
    titles.pack_start(cwd_label, False, False, 0)
    top.pack_start(titles, True, True, 0)
    box.pack_start(top, False, False, 0)

    # Checkbutton: Não mostrar novamente
    show_again = Gtk.CheckButton(label="Não mostrar novamente")
    show_again.get_style_context().add_class("dialog-check")
    # Load current setting
    current_setting = get_setting("dont_show_close_confirmation", False)
    show_again.set_active(current_setting)
    box.pack_start(show_again, False, False, 12)

    body = Gtk.Label(
        label=(
            "Os processos em execução neste terminal serão interrompidos. "
            "Os demais terminais continuarão ativos."
        ),
        xalign=0.0,
    )
    body.get_style_context().add_class("dialog-body")
    body.set_line_wrap(True)
    body.set_max_width_chars(48)
    box.pack_start(body, False, False, 0)

    buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    buttons.set_halign(Gtk.Align.END)
    buttons.set_margin_top(6)

    cancel_button = Gtk.Button(label="Cancelar")
    cancel_button.get_style_context().add_class("dialog-btn")
    cancel_button.set_can_default(True)
    cancel_button.connect("clicked", lambda *_: dialog.response(Gtk.ResponseType.CANCEL))

    delete_button = Gtk.Button(label="Excluir")
    delete_button.get_style_context().add_class("dialog-btn destructive")
    delete_button.connect("clicked", lambda *_: dialog.response(Gtk.ResponseType.APPLY))

    buttons.pack_start(cancel_button, False, False, 0)
    buttons.pack_start(delete_button, False, False, 0)
    box.pack_start(buttons, False, False, 0)

    # Handle the checkbutton state
    def on_toggle_active(_widget, *args):
        set_setting("dont_show_close_confirmation", show_again.get_active())

    show_again.connect("toggled", on_toggle_active)

    dialog.connect("key-press-event", on_key_press)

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
