"""Preferências do TermSwarm: tema visual e confirmação de fechamento."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk  # noqa: E402

from config.settings import get_setting, set_setting  # noqa: E402
from config.themes import THEME_ORDER, THEMES, normalize_theme_id  # noqa: E402


def _hex_rgb(color: str) -> tuple[float, float, float]:
    color = color.lstrip("#")
    if len(color) == 3:
        color = "".join(ch * 2 for ch in color)
    try:
        return (
            int(color[0:2], 16) / 255.0,
            int(color[2:4], 16) / 255.0,
            int(color[4:6], 16) / 255.0,
        )
    except ValueError:
        return (0.5, 0.5, 0.5)


def _rounded_rect(cr, x, y, w, h, r) -> None:
    r = min(r, w / 2.0, h / 2.0)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -1.5708, 0.0)
    cr.arc(x + w - r, y + h - r, r, 0.0, 1.5708)
    cr.arc(x + r, y + h - r, r, 1.5708, 3.14159)
    cr.arc(x + r, y + r, r, 3.14159, 4.71239)
    cr.close_path()


def _build_theme_preview(theme_id: str) -> Gtk.DrawingArea:
    """Mini-prévia vetorial com as cores reais do tema."""
    theme = THEMES[theme_id]
    bg, sidebar, accent = theme.preview
    area = Gtk.DrawingArea()
    area.set_size_request(74, 46)
    area.set_hexpand(False)

    def on_draw(_widget, cr) -> bool:
        alloc = _widget.get_allocation()
        w, h = float(alloc.width), float(alloc.height)
        radius = 7.0

        # Fundo principal.
        cr.set_source_rgb(*_hex_rgb(bg))
        _rounded_rect(cr, 0.5, 0.5, w - 1, h - 1, radius)
        cr.fill_preserve()
        cr.set_line_width(1.0)
        cr.set_source_rgba(1, 1, 1, 0.14)
        cr.stroke()

        # Faixa da sidebar (recortada ao raio do card).
        cr.save()
        _rounded_rect(cr, 0.5, 0.5, w - 1, h - 1, radius)
        cr.clip()
        sidebar_w = max(14.0, w * 0.26)
        cr.set_source_rgb(*_hex_rgb(sidebar))
        cr.rectangle(0, 0, sidebar_w, h)
        cr.fill()

        # Ponto indicador de sessão na sidebar.
        cr.set_source_rgb(*_hex_rgb(accent))
        cr.arc(sidebar_w / 2.0, h * 0.30, 2.4, 0, 6.2832)
        cr.fill()

        # Linhas de conteúdo no terminal (uma em destaque).
        line_x = sidebar_w + 7.0
        cr.set_source_rgb(*_hex_rgb(accent))
        _rounded_rect(cr, line_x, h * 0.24, w * 0.34, 3.2, 1.6)
        cr.fill()
        cr.set_source_rgba(1, 1, 1, 0.30)
        _rounded_rect(cr, line_x, h * 0.46, w * 0.52, 2.4, 1.2)
        cr.fill()
        _rounded_rect(cr, line_x, h * 0.62, w * 0.42, 2.4, 1.2)
        cr.fill()
        cr.restore()
        return False

    area.connect("draw", on_draw)
    return area


def _build_theme_section(parent: Gtk.Window) -> Gtk.Widget:
    """Seção "Aparência / Tema" com quatro cards de prévia."""
    section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

    title = Gtk.Label(label="Aparência", xalign=0.0)
    title.get_style_context().add_class("dialog-title")
    section.pack_start(title, False, False, 0)

    subtitle = Gtk.Label(
        label="Escolha o tema de toda a interface. A troca é aplicada na hora.",
        xalign=0.0,
    )
    subtitle.get_style_context().add_class("dialog-body")
    subtitle.set_line_wrap(True)
    section.pack_start(subtitle, False, False, 0)

    current = normalize_theme_id(getattr(getattr(parent, "settings", None), "theme_name", None) or get_setting("theme_name", "default"))

    cards: dict[str, tuple[Gtk.Button, Gtk.Label]] = {}
    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    row.set_homogeneous(True)

    def refresh() -> None:
        for theme_id, (button, label) in cards.items():
            selected = theme_id == current
            context = button.get_style_context()
            if selected:
                context.add_class("theme-card-selected")
            else:
                context.remove_class("theme-card-selected")
            label.set_text(("✓ " if selected else "") + THEMES[theme_id].label)

    for theme_id in THEME_ORDER:
        card = Gtk.Button()
        card.set_relief(Gtk.ReliefStyle.NONE)
        card.set_can_focus(True)
        card.get_style_context().add_class("theme-card")
        card.set_tooltip_text(f"Tema {THEMES[theme_id].label}")

        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        inner.set_border_width(5)
        preview = _build_theme_preview(theme_id)
        label = Gtk.Label(label=THEMES[theme_id].label)
        label.get_style_context().add_class("theme-card-label")
        inner.pack_start(preview, False, False, 0)
        inner.pack_start(label, False, False, 0)
        card.add(inner)

        def on_click(_button, tid=theme_id) -> None:
            nonlocal current
            current = tid
            if hasattr(parent, "apply_theme"):
                parent.apply_theme(tid)
            else:
                set_setting("theme_name", tid)
            refresh()

        card.connect("clicked", on_click)
        cards[theme_id] = (card, label)
        row.pack_start(card, True, True, 0)

    section.pack_start(row, False, False, 0)
    refresh()
    return section


def _build_workspace_restore_section(parent: Gtk.Window) -> tuple[Gtk.Widget, Gtk.Switch]:
    """Seção de restauração automática do workspace (Etapa 1)."""
    section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

    title = Gtk.Label(label="Workspaces", xalign=0.0)
    title.get_style_context().add_class("dialog-title")
    section.pack_start(title, False, False, 0)

    desc = Gtk.Label(
        label=(
            "Salva abas, divisões, proporções, diretórios e agentes do ambiente "
            "e restaura tudo ao abrir o TermSwarm novamente."
        ),
        xalign=0.0,
    )
    desc.get_style_context().add_class("dialog-body")
    desc.set_line_wrap(True)
    desc.set_max_width_chars(46)
    section.pack_start(desc, False, False, 0)

    switch = Gtk.Switch()
    switch.get_style_context().add_class("switch")
    settings_obj = getattr(parent, "settings", None)
    current = getattr(settings_obj, "restore_workspace", None)
    if current is None:
        current = get_setting("restore_workspace", True)
    switch.set_active(bool(current))

    row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    row.pack_start(switch, False, False, 0)
    hint = Gtk.Label(
        label="Restaurar workspace ao iniciar" if switch.get_active()
        else "Não restaurar workspace ao iniciar",
        xalign=0.0,
    )
    hint.get_style_context().add_class("dialog-body")
    row.pack_start(hint, False, False, 0)
    section.pack_start(row, False, False, 0)

    def on_notify(_switch, _pspec) -> None:
        hint.set_text(
            "Restaurar workspace ao iniciar"
            if switch.get_active()
            else "Não restaurar workspace ao iniciar"
        )

    switch.connect("notify::active", on_notify)
    return section, switch


def _build_notifications_section(parent: Gtk.Window):
    """Seção de notificações inteligentes e som nativo."""
    section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

    title = Gtk.Label(label="Notificações de agentes", xalign=0.0)
    title.get_style_context().add_class("dialog-title")
    section.pack_start(title, False, False, 0)

    desc = Gtk.Label(
        label=(
            "Avisos estruturados de conclusão, permissões, interações e erros "
            "dos agentes. Os destaques das abas e da barra lateral permanecem "
            "visuais; as notificações do sistema usam o Gio.Notification."
        ),
        xalign=0.0,
    )
    desc.get_style_context().add_class("dialog-body")
    desc.set_line_wrap(True)
    desc.set_max_width_chars(46)
    section.pack_start(desc, False, False, 0)

    settings_obj = getattr(parent, "settings", None)

    def value(name: str, default: bool) -> bool:
        if settings_obj is not None and hasattr(settings_obj, name):
            return bool(getattr(settings_obj, name))
        return bool(get_setting(name, default))

    master = Gtk.Switch()
    master.get_style_context().add_class("switch")
    master.set_active(value("notifications_enabled", True))
    master_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    master_label = Gtk.Label(
        label="Ativar notificações do sistema", xalign=0.0
    )
    master_label.set_hexpand(True)
    master_row.pack_start(master_label, True, True, 0)
    master_row.pack_start(master, False, False, 0)
    section.pack_start(master_row, False, False, 0)

    type_specs = (
        ("notify_completed", "Tarefas concluídas", True),
        ("notify_authorization", "Autorizações e permissões", True),
        ("notify_interaction", "Interações e perguntas", True),
        ("notify_error", "Erros relevantes", True),
    )
    type_controls: dict[str, Gtk.CheckButton] = {}
    type_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    for key, label, default in type_specs:
        check = Gtk.CheckButton.new_with_label(label)
        check.set_active(value(key, default))
        check.get_style_context().add_class("notification-type-check")
        type_box.pack_start(check, False, False, 0)
        type_controls[key] = check
    section.pack_start(type_box, False, False, 0)

    sound = Gtk.Switch()
    sound.get_style_context().add_class("switch")
    sound.set_active(value("notification_sound_enabled", True))
    sound_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    sound_label = Gtk.Label(
        label="Som discreto (campainha nativa do sistema)", xalign=0.0
    )
    sound_label.set_hexpand(True)
    sound_row.pack_start(sound_label, True, True, 0)
    sound_row.pack_start(sound, False, False, 0)
    section.pack_start(sound_row, False, False, 0)

    sound_hint = Gtk.Label(
        label=(
            "O TermSwarm não inclui arquivos de áudio; quando ativado, usa a "
            "campainha do GDK/desktop."
        ),
        xalign=0.0,
    )
    sound_hint.get_style_context().add_class("dialog-body")
    sound_hint.set_line_wrap(True)
    sound_hint.set_max_width_chars(46)
    section.pack_start(sound_hint, False, False, 0)

    def sync_sensitivity() -> None:
        enabled = master.get_active()
        for check in type_controls.values():
            check.set_sensitive(enabled)
        sound.set_sensitive(enabled)

    master.connect("notify::active", lambda *_: sync_sensitivity())
    sync_sensitivity()

    controls = {
        "master": master,
        "types": type_controls,
        "sound": sound,
    }
    return section, controls


def show_preferences(parent: Gtk.Window) -> None:
    """Exibe a tela de preferências do TermSwarm."""
    dialog = Gtk.Dialog(
        title="Preferências do TermSwarm",
        transient_for=parent,
        modal=True,
        destroy_with_parent=True,
    )
    dialog.set_default_size(470, -1)
    dialog.set_resizable(False)
    dialog.get_style_context().add_class("confirm-dialog")

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
    box.set_border_width(18)
    box.get_style_context().add_class("dialog-content")
    dialog.get_content_area().pack_start(box, True, True, 0)

    # ----- Aparência / temas
    box.pack_start(_build_theme_section(parent), False, False, 0)

    separator = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
    separator.get_style_context().add_class("preferences-separator")
    box.pack_start(separator, False, False, 2)

    # ----- Confirmação antes de encerrar terminal
    switch_label = Gtk.Label(label="Confirmar antes de encerrar terminal")
    switch_label.get_style_context().add_class("dialog-title")
    box.pack_start(switch_label, False, False, 0)

    switch = Gtk.Switch()
    switch.get_style_context().add_class("switch")

    current_value = get_setting("confirm_terminal_deletion", True)
    switch.set_active(current_value)

    desc = Gtk.Label(
        label=(
            "Quando ativado, exibe um diálogo de confirmação antes de encerrar "
            "um terminal. Quando desativado, o terminal é encerrado diretamente."
        ),
        xalign=0.0,
    )
    desc.get_style_context().add_class("dialog-body")
    desc.set_line_wrap(True)
    desc.set_max_width_chars(46)
    box.pack_start(desc, False, False, 0)

    switch_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    switch_row.pack_start(switch, False, False, 0)
    switch_hint = Gtk.Label(
        label="Ativado" if current_value else "Desativado", xalign=0.0
    )
    switch_hint.get_style_context().add_class("dialog-body")
    switch_row.pack_start(switch_hint, False, False, 0)
    box.pack_start(switch_row, False, False, 0)

    def on_switch_notify(_switch, _pspec) -> None:
        switch_hint.set_text("Ativado" if switch.get_active() else "Desativado")

    switch.connect("notify::active", on_switch_notify)

    notifications_section, notification_controls = _build_notifications_section(parent)
    box.pack_start(notifications_section, False, False, 0)

    separator_notifications = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
    separator_notifications.get_style_context().add_class("preferences-separator")
    box.pack_start(separator_notifications, False, False, 2)

    workspace_section, restore_workspace_switch = _build_workspace_restore_section(parent)
    box.pack_start(workspace_section, False, False, 0)

    separator2 = Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL)
    separator2.get_style_context().add_class("preferences-separator")
    box.pack_start(separator2, False, False, 0)

    # Botões
    buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    buttons.set_halign(Gtk.Align.END)
    buttons.set_margin_top(8)

    cancel_button = Gtk.Button(label="Fechar")
    cancel_button.get_style_context().add_class("dialog-btn")
    cancel_button.connect("clicked", lambda *_: dialog.response(Gtk.ResponseType.CLOSE))

    apply_button = Gtk.Button(label="Aplicar")
    apply_button.get_style_context().add_class("dialog-btn")

    def on_apply(_button) -> None:
        set_setting("confirm_terminal_deletion", switch.get_active())
        restore_value = restore_workspace_switch.get_active()
        set_setting("restore_workspace", restore_value)

        notification_values = {
            "notifications_enabled": notification_controls["master"].get_active(),
            "notification_sound_enabled": notification_controls["sound"].get_active(),
        }
        for key, check in notification_controls["types"].items():
            notification_values[key] = check.get_active()
        for key, value in notification_values.items():
            set_setting(key, value)

        settings_obj = getattr(parent, "settings", None)
        if settings_obj is not None:
            try:
                settings_obj.restore_workspace = restore_value
                for key, value in notification_values.items():
                    setattr(settings_obj, key, value)
            except Exception:
                pass
        dialog.response(Gtk.ResponseType.CLOSE)

    apply_button.connect("clicked", on_apply)

    buttons.pack_start(cancel_button, False, False, 0)
    buttons.pack_start(apply_button, False, False, 0)
    box.pack_start(buttons, False, False, 0)

    dialog.show_all()
    apply_button.grab_default()
    apply_button.grab_focus()
    try:
        dialog.run()
    finally:
        dialog.destroy()
