"""Preferências do TermSwarm."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk, Pango  # noqa: E402

from config.settings import get_setting, set_setting  # noqa: E402


def show_preferences(parent: Gtk.Window) -> None:
    """Exibe a tela de preferências do TermSwarm."""
    dialog = Gtk.Dialog(
        title="Preferências do TermSwarm",
        transient_for=parent,
        modal=True,
        destroy_with_parent=True,
    )
    dialog.set_default_size(400, -1)
    dialog.set_resizable(False)
    dialog.get_style_context().add_class("confirm-dialog")

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    box.set_border_width(16)
    box.get_style_context().add_class("dialog-content")
    dialog.get_content_area().pack_start(box, True, True, 0)

    # Switch: Confirmar antes de encerrar terminal
    switch_label = Gtk.Label(label="Confirmar antes de encerrar terminal")
    switch_label.get_style_context().add_class("dialog-title")
    box.pack_start(switch_label, False, False, 8)

    switch = Gtk.Switch()
    switch.get_style_context().add_class("switch")
    
    # Load current setting
    current_value = get_setting("confirm_terminal_deletion", True)
    switch.set_active(current_value)
    box.pack_start(switch, False, False, 8)

    # Description
    desc = Gtk.Label(
        label=(
            "Quando ativado, exibe um diálogo de confirmação antes de encerrar "
            "um terminal. Quando desativado, o terminal é encerrado diretamente."
        ),
        xalign=0.0,
    )
    desc.get_style_context().add_class("dialog-body")
    desc.set_line_wrap(True)
    desc.set_max_width_chars(38)
    box.pack_start(desc, False, False, 12)

    # Botões
    buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    buttons.set_halign(Gtk.Align.END)
    buttons.set_margin_top(8)

    cancel_button = Gtk.Button(label="Fechar")
    cancel_button.get_style_context().add_class("dialog-btn")
    cancel_button.connect("clicked", lambda *_: dialog.response(Gtk.ResponseType.CLOSE))

    apply_button = Gtk.Button(label="Aplicar")
    apply_button.get_style_context().add_class("dialog-btn")
    apply_button.connect("clicked", lambda *_: (
        set_setting("confirm_terminal_deletion", switch.get_active()),
        dialog.response(Gtk.ResponseType.CLOSE)
    ))

    buttons.pack_start(cancel_button, False, False, 0)
    buttons.pack_start(apply_button, False, False, 0)
    box.pack_start(buttons, False, False, 0)

    dialog.show_all()
    apply_button.grab_default()
    apply_button.grab_focus()
    try:
        response = dialog.run()
    finally:
        dialog.destroy()
