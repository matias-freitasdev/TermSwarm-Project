<p align="center">
  <img src="assets/swarm_logo.jpeg" alt="TermSwarm logo" width="180">
</p>

# TermSwarm

**TermSwarm 1.1.0** is a native Linux graphical terminal with independent
shell sessions, **Split Terminal**, **inner tabs with independent split
trees**, **four live-switchable themes** and first-class support for Codex,
Claude Code, Gemini CLI and OpenCode — built in Python 3 + GTK 3 +
PyGObject + VTE 2.91.

## Table of contents

1. [Description](#description)
2. [Main features](#main-features)
3. [Screenshots](#screenshots)
4. [Technologies and architecture](#technologies-and-architecture)
5. [System requirements and dependencies](#system-requirements-and-dependencies)
6. [Installation on Linux Mint/Ubuntu and other compatible distributions](#installation-on-linux-mintubuntu-and-other-compatible-distributions) — dependencies, [`.deb` package](#debian-package-deb-package), [local install](#local-installation)
7. [Running without installing](#running-without-installing)
8. [Local installation](#local-installation)
9. [Uninstallation](#uninstallation)
10. [Using sessions and switching between terminals](#using-sessions-and-switching-between-terminals)
11. [Creating sessions of Codex, Claude Code, Gemini CLI and OpenCode](#creating-sessions-of-codex-claude-code-gemini-cli-and-opencode)
12. [Agent notifications](#agent-notifications)
13. [Quota bar and per-provider limitations](#quota-bar-and-per-provider-limitations)
14. [Keyboard shortcuts](#keyboard-shortcuts)
15. [Command Palette](#command-palette)
16. [Available settings](#available-settings)
17. [Project directory structure](#project-directory-structure)
18. [Running the tests](#running-the-tests)
19. [Known limitations](#known-limitations)
20. [Roadmap](#roadmap)
21. [Contributing and license](#contributing-and-license)

## Description

TermSwarm solves the problem of managing multiple terminal sessions in a
single graphical window. Each session gets its own PTY, shell, working
directory, scrollback and state; switching between sessions does not
restart or suspend what is running in them. It does not use Electron,
Node, tmux or external services.

The interface is written in Portuguese. It has a dark sidebar with
dark-purple selection, a terminal area occupying the rest of the window,
and visual preferences persisted in JSON.

## Main features

- **Split Terminal (horizontal & vertical):** divide any terminal into
  resizable panes rendered as recursive GTK `Paned` widgets. Each pane is a
  real terminal with its own PTY, shell, process and PID, and closing a pane
  collapses the split automatically.
- **Temporary pane zoom (`Ctrl+Shift+M`):** maximize any pane to fill the
  whole terminal content area while the other panes are only hidden — the
  split tree, divider proportions, terminals, PTYs, processes and scrollback
  are never destroyed or recreated. Zoom is per inner tab, is not persisted,
  and can be restored with the same shortcut, the floating
  **Restaurar painéis** button, the Command Palette or the pane context menu.
- **Inner tabs per session:** every sidebar session contains a protected
  anchor tab plus optional extra tabs, each one an independent terminal
  root. **Every tab owns its split tree**, so panes in one tab never mix with
  another; switching tabs preserves layouts, processes and scrollback.
- **Automatic workspace restore:** sessions (name and agent), inner tabs
  (custom titles and active tab), split trees with orientations and
  proportions, each terminal's working directory, active panel and active
  sidebar session are saved to `~/.config/termswarm/workspace.json`
  atomically and restored on the next launch. Restoration creates new
  shells/PTYs and reopens configured agents when installed; it never
  restarts old processes or replays commands. A missing directory falls back
  to the home directory with a non-blocking notice. Preferences →
  **Workspaces** has a switch to enable/disable restoration
  (`restore_workspace`); if restoration fails the previous workspace file
  is preserved and a standard terminal opens.
- **Four visual themes:** **Padrão** (the original dark purple), **Galaxy**
  (deep-space blue/violet), **Forest** (emerald) and **Graphite**
  (monochrome gray). Themes restyle the whole window — header, sidebar,
  tabs, splits, menus, dialogs, entries, selections and the VTE palette —
  switch instantly without restarting, and the choice is persisted.
- **Keyboard Shortcuts center:** the `?` button in the header opens a
  searchable, categorized reference of every shortcut (sessions, tabs,
  splits, navigation, terminal and app), with keycap styling that follows
  the active theme.
- **Command Palette (`Ctrl+Shift+P`):** a compact overlay integrated into the
  main window with real-time search (name, description, category, keywords
  and shortcuts), keyboard navigation and contextual command availability.
  It is sourced from the same central shortcut registry and reuses existing
  callbacks instead of duplicating features; its styles follow the active
  theme.
- **Robust agent discovery:** Codex, Claude Code, Gemini CLI and OpenCode are
  found even when launched from a desktop `.desktop` entry with a reduced
  `PATH`, including `~/.local/bin`, npm global and every Node version
  installed through nvm/fnm/volta/asdf/mise/pnpm/yarn/bun.
- **Independent sessions:** each `Terminal N` has its own PTY, shell,
  `cwd`, scrollback and state. Processes in the foreground keep running
  when switching sessions.
- **Monotonic numbering:** in the same run, `Terminal 1`, `Terminal 2`,
  … never reuse a deleted number.
- **Sidebar:** titled "Terminais", with a `+` button, a scrollable list
  of rows (icon, name, current directory, a discrete activity
  indicator, delete button), selection in dark purple and a draggable
  divider of adjustable width.
- **Collapsible sidebar:** a button in the header hides/shows the
  sidebar. The `sidebar-hidden` CSS class is applied to the paned, and
  the preferred width (`settings.sidebar_width`) is preserved.
- **New Tab (Nova aba):** a fixed button in the sidebar footer opens a
  menu with Codex, Claude Code, Gemini CLI and OpenCode (only installed
  ones are selectable), plus "Terminal normal". Selecting an agent
  creates an independent session running the real CLI in the terminal.
- **Agent identity in the sidebar:** agent session rows show the
  real brand images from `assets/`:
  `assets/codex.png`, `assets/claude.webp`, `assets/gemini.png` and
  `assets/opencode.png`. Terminal rows keep the terminal icon.
- **Model detection:** for Codex (session transcripts), Claude Code
  (official status line) and Gemini CLI (session JSONL), the session
  name becomes `Label — Model` once the model is detected. OpenCode
  has no model detection yet (its name stays `OpenCode`).
- **Intelligent agent notifications:** structured, event-driven detection
  of completed turns, permission/authorization prompts, questions/forms and
  relevant errors. Events come from official Claude/Gemini hooks, Codex
  rollout JSONL and an OpenCode server plugin — never from terminal silence
  or common output words. TermSwarm sends native `Gio.Notification` messages,
  shows color-coded dots/classes on the corresponding inner tab and sidebar
  row, deduplicates repeated signals, suppresses duplicate authorization
  alerts while a prompt is pending and clears highlights when the session/tab
  is accessed. Preferences → **Notifications** controls the master switch,
  each event type and the optional native bell.
- **Quota bar:** agent session rows show a discrete quota bar below
  the name, with green/yellow/orange/red/unavailable states. See
  [Quota bar and per-provider limitations](#quota-bar-and-per-provider-limitations).
- **Activity indicator:** a small dot per row that stays on for ~1.1 s
  after the session produced output.
- **Close with confirmation:** the trash icon opens a dialog naming
  the terminal and warning that its processes will be terminated.
  "Cancelar" (default, or `Esc`) does nothing; "Encerrar" kills only
  that session.
- **Appearance & themes:** an "Aa" popover in the header for font size and
  scrollback; a **Preferences → Aparência** section with live preview cards
  for the four themes; font shortcuts; draggable divider; width, window
  size, maximized state and the selected theme persisted in JSON.

### Themes

Open the gear button in the header → **Aparência** and click a preview card.
The change is applied immediately to the whole interface and to the terminal
colors, and restored on the next launch.

| Theme | Identity |
| --- | --- |
| **Padrão** | Original dark background with violet accents |
| **Galaxy** | Deep navy/space blue with blue + violet highlights |
| **Forest** | Dark forest green with emerald accents |
| **Graphite** | Minimalist black/gray/white monochrome |

Themes are defined once as semantic design tokens in
`src/config/themes.py`; the GTK stylesheet references them through generated
`@define-color` variables, and the VTE palette is updated from the same
definition. No restart is required.
- **Current directory:** the integrated shell emits OSC 7 at each
  prompt (Bash via a temporary `--rcfile`; zsh via a `ZDOTDIR`
  shim), without touching `~/.bashrc` or `~/.zshrc`. Other shells
  fall back to polling `/proc/<pid>/cwd` every 1.5 s.

## Screenshots

This repository does not include screenshots.

## Technologies and architecture

TermSwarm uses only system packages (no PyPI dependencies at runtime).
The stack is: Python 3, GTK 3, PyGObject, VTE 2.91, GLib.

```
app.py                      entry point
install.sh                  local install/uninstall script
packaging/termswarm.desktop desktop entry
requirements.txt            runtime dependencies (system packages)
requirements-dev.txt        pytest (tests only)
pytest.ini                  pytest configuration
src/
  main.py                   CLI, checks for root/DISPLAY/GI
  application.py           Gtk.Application, Unix signals, CSS, runtime dir
  paths.py / version.py    paths and version
  config/
    settings.py            Settings, defaults, validation and limits
    storage.py             atomic JSON read/write of preferences
    workspace.py           workspace model, validation and atomic persistence
    themes.py              centralized design tokens and the four themes
  agents/
    discovery.py           robust CLI lookup (PATH + nvm/fnm/volta/asdf/mise/...)
  terminal/
    shell_integration.py   environment, temporary bash rcfile, zsh shim
    terminal_session.py    VTE widget, PTY, OSC 7, cwd fallback, fg check, colors
    session_manager.py     creation, numbering, selection, closing, shutdown
    panel_manager.py       lifecycle of split panes and extra-tab root terminals
    tab_manager.py         pure inner-tab model with protected anchor tab
    process_manager.py     collect and terminate asynchronously via /proc + GLib
    cwd_tracker.py         OSC 7 parser and formatting with ~
  ui/
    main_window.py         window, header, shortcuts, popover, paned, closing
    sidebar.py / session_item.py  session list, rows, activity indicator
    terminal_view.py       terminal page with VTE, scrollbar and context menu
    pane_tree.py           pure binary split tree (recursive panes)
    split_view.py          GTK renderer for the split tree (reparents pages;
                           owns the temporary pane-zoom stage/indicator)
    tab_strip.py           inner-tab bar with inline rename
    preferences.py         preferences dialog and theme picker with previews
    dialogs.py             confirm/close dialogs and errors
    theme.py / icons.py    theme CSS provider (live reload) and cached SVG icons
  resources/
    styles/theme.css       tokenized dark theme (four palettes via @define-color)
    icons/*.svg            icons (plus, sidebar, gear, terminal, trash, ...)
tests/                       automated tests (pytest)
assets/                     logo and agent brand images
```

Flow summary:

1. `TermSwarmApplication.do_startup` loads preferences, installs the
   CSS, creates a private temporary directory
   (`/tmp/termswarm-*`) for shell integration files and registers
   handlers for `SIGTERM`, `SIGINT` and `SIGHUP` in the GLib loop.
2. `MainWindow` builds the header (title, "Aa" button and controls) and
   a `Gtk.Paned` with the sidebar and a `Gtk.Stack` of terminal pages.
3. On startup, if `restore_workspace` is enabled and
   `workspace.json` is valid, the window recreates sessions, inner tabs,
   split trees (with proportions), working directories and the active
   tab/panel/session. Invalid JSON or a failed restoration falls back to a
   standard terminal without overwriting the previous workspace file.
4. `SessionManager` creates each new `TerminalSession`; the VTE opens
   the PTY and runs the user's shell (`$SHELL` or the passwd shell),
   with `TERM=xterm-256color`, `COLORTERM=truecolor`,
   `TERMSWARM=1` and
   `TERMSWARM_SESSION_ID=<execution-id>-<number>`.
5. The shell emits OSC 7, updating the current directory in the
   sidebar. The VTE handles rendering, colors, Unicode, resizing
   and scrollback.
6. Visual changes update the interface immediately and are saved
   with a 400 ms debounce; workspace changes are saved with a 500 ms
   debounce (and on close) using atomic writes. On close, preferences
   are saved again.

Process termination protocol (see [Known limitations](#known-limitations)
for details): `SIGTERM` first, then `SIGHUP` for shells, then
`SIGKILL` after a 2 s grace; processes are matched by session roots,
descendants, session group, and the `TERMSWARM_SESSION_ID` env tag.

## System requirements and dependencies

Verified environment: Linux Mint 22.3 Xfce (Ubuntu 24.04 base),
kernel 6.8.0-146-generic, X11 with `DISPLAY=:0.0`, Python 3.12.3,
PyGObject 3.48.2, GTK 3.24.41, VTE 0.76.0 (API 2.91), GLib 2.80.0,
Bash 5.2.21. `fish` is used to validate the cwd fallback; `zsh` is not
installed in the verified environment (the zsh shim is generated, but
the optional syntax test is skipped).

System packages (already present in a standard Linux Mint install;
no `pip install` needed):

```bash
sudo apt install python3 python3-gi python3-gi-cairo \
                 gir1.2-gtk-3.0 gir1.2-vte-2.91
```

`fonts-jetbrains-mono` is optional (it is the default font and
Pango falls back automatically if absent). Pure Wayland was not
tested; GTK 3 works via XWayland.

## Installation on Linux Mint/Ubuntu and other compatible distributions

The runtime system packages (already present on a standard Linux Mint
install) are:

```bash
sudo apt install python3 python3-gi python3-gi-cairo \
                 gir1.2-gtk-3.0 gir1.2-vte-2.91
```

For a system-wide install with an application-menu entry, use the
[`.deb` package](#debian-package-deb-package) below. For a per-user
install without `sudo`, see [Local installation](#local-installation).

### Debian package (`.deb`)

The recommended way to install TermSwarm system-wide on Linux Mint,
Ubuntu and Debian is the generated `.deb` package. It adds the
`termswarm` command to `/usr/bin`, installs the application under
`/usr/lib/termswarm`, and registers an application-menu entry using the
official logo (`assets/swarm_logo.jpeg`, rasterized to hicolor PNGs).

> **Release 1.1.0 is validated on Linux Mint 22.x** (and targets
> Ubuntu 24.04 / Debian-compatible releases with GTK 3.24+, VTE 2.91 and
> Python 3.12). The package depends only on the system GTK/VTE/PyGObject
> stack and preserves `~/.config/termswarm/` on upgrades.

#### Build the package

From the project root:

```bash
./build-deb.sh
# -> dist/termswarm_1.1.0_amd64.deb
```

Build requirements: `dpkg-deb` (already present on Debian/Ubuntu) and
`python3`; icon regeneration uses Pillow (`python3-pil`) or
PyGObject/GdkPixbuf (already required to run the app). The PNG icon set
is committed under `packaging/hicolor/` and can be regenerated from the
JPEG logo at any time:

```bash
python3 packaging/generate_icons.py   # rewrites packaging/hicolor/
./build-deb.sh --skip-icons           # or build reusing the committed PNGs
```

#### Install

```bash
# Resolves all dependencies automatically (recommended):
sudo apt install ./dist/termswarm_1.1.0_amd64.deb

# Or with dpkg, then fix dependencies if apt reported missing ones:
sudo dpkg -i dist/termswarm_1.1.0_amd64.deb
sudo apt -f install
```

What the package installs:

| Path | Contents |
| --- | --- |
| `/usr/bin/termswarm` | launcher wrapper (`exec python3 -B /usr/lib/termswarm/app.py "$@"`, no bytecode writes into `/usr`) |
| `/usr/lib/termswarm/` | `app.py`, `src/` and `assets/` (code, CSS, SVG icons, agent images) |
| `/usr/share/applications/io.github.termswarm.TermSwarm.desktop` | menu entry (`Exec=/usr/bin/termswarm`, `Icon=termswarm`) |
| `/usr/share/icons/hicolor/<size>/apps/termswarm.png` | logo in 16, 22, 24, 32, 48, 64, 128, 256 and 512 px |
| `/usr/share/doc/termswarm/` | copyright and changelog |

Declared dependencies: `python3 (>= 3.10)`, `python3-gi`,
`python3-gi-cairo`, `gir1.2-gtk-3.0`, `gir1.2-vte-2.91`,
`gir1.2-gdkpixbuf-2.0` and `hicolor-icon-theme`. Recommended packages:
`desktop-file-utils` (menu cache refresh), `fonts-jetbrains-mono`
(default font) and `webp-pixbuf-loader` (renders the Claude WebP agent
image; without it the bundled SVG fallback is used).

After installation, launch TermSwarm from the application menu (search
for "TermSwarm") or from a terminal:

```bash
termswarm
termswarm --version     # TermSwarm 1.1.0
```

The package maintainer scripts run `update-desktop-database` and
`gtk-update-icon-cache`, so the menu entry and icon appear without
logging out.

#### Uninstall the package

```bash
sudo apt remove termswarm      # keeps ~/.config/termswarm preferences
# or: sudo dpkg -r termswarm
```

Removal deletes `/usr/bin/termswarm`, `/usr/lib/termswarm`, the desktop
entry and the installed icons, then refreshes the menu/icon caches.
Preferences in `~/.config/termswarm/` are never touched; delete that
folder manually for a full reset.

> **Coexistence with the per-user installer:** a launcher or menu entry
> created by `./install.sh` in `~/.local` takes precedence over the
> system package (standard XDG ordering). To validate or use the `.deb`
> entry, remove the per-user copy first with `./install.sh --uninstall`.

## Running without installing

From the project folder:

```bash
./app.py
```

Options:

```bash
./app.py --help      # help
./app.py --version   # TermSwarm 1.1.0
./app.py --debug     # detailed logs on stderr
```

TermSwarm requires a graphical session (`DISPLAY` or
`WAYLAND_DISPLAY`), refuses to run as `root`, and checks the
GTK/VTE dependencies before opening the window.

## Local installation

```bash
./install.sh
```

The installer **does not use sudo** and writes only into the current
user's directories:

- `~/.local/bin/termswarm` — symlink to `app.py`
- `~/.local/share/applications/io.github.termswarm.TermSwarm.desktop` — menu entry
- `~/.local/share/icons/hicolor/<size>/apps/termswarm.png` — logo icons
  generated from `assets/swarm_logo.jpeg` (the legacy SVG icon is removed
  from the user theme to avoid shadowing the new logo)

Then run `termswarm` (if `~/.local/bin` is in `PATH`) or look for
"TermSwarm" in the application menu. To remove:

```bash
./install.sh --uninstall
```

Uninstallation removes the launcher, the `.desktop` and the icon, but
keeps the preferences. The project can be moved or deleted afterwards;
re-run `./install.sh` from the new location (or `--uninstall` first).

## Uninstallation

For the `.deb` package:

```bash
sudo apt remove termswarm      # or: sudo dpkg -r termswarm
```

For the per-user installation:

```bash
./install.sh --uninstall
```

Both remove the launcher, the `.desktop` file and the icons, but keep
the preferences in `~/.config/termswarm/`. For the local installer the
project files stay in place; delete them if you no longer want to keep
the project. To also erase preferences:

```bash
rm -rf ~/.config/termswarm
```

## Using sessions and switching between terminals

- Click a row in the sidebar to select it.
- `Ctrl+Tab` selects the next session (circular).
- `Ctrl+Shift+Tab` selects the previous session (circular).
- `Ctrl+1`, `Ctrl+2`, `Ctrl+3` select the 1st, 2nd or 3rd session
  in the sidebar list.
- `Ctrl+Shift+T` creates a new terminal session.
- `Esc` cancels the close dialog; "Cancelar" (default) does nothing.
- The trash icon on a row opens the close dialog for that session.

## Creating sessions of Codex, Claude Code, Gemini CLI and OpenCode

Use the **New Tab (Nova aba)** button at the bottom of the sidebar.
The menu lists Codex, Claude Code, Gemini CLI, OpenCode (only when
installed) and "Terminal normal".

Selecting an agent creates an independent session that runs the real
CLI in the terminal. The session name is the agent label (e.g.,
"Gemini"); once the model is detected, it becomes
`Label — Model` (e.g., "Gemini — 2.5 Flash"). Each agent row shows
the agent logo from `assets/` (codex.png, claude.webp, gemini.png,
opencode.png) and the quota bar.

Model detection:

- **Codex:** reads model metadata from local session transcripts.
- **Claude Code:** reads model and quota from the official status
  line (a temporary statusline script is created per session; the
  cache file is written with mode 0600).
- **Gemini CLI:** reads model metadata from the session JSONL file.
- **OpenCode:** no model detection (the name stays "OpenCode").

## Agent notifications

TermSwarm 1.1 includes **Etapa 3 — Intelligent agent notifications**. The
runtime emits normalized `AgentEvent` objects and the GTK layer decides how to
present them. There is no timer watching for silence and no keyword matching
over terminal output.

### Supported signals by agent

| Agent | Completion | Authorization | Interaction | Error | Source / limitation |
| --- | --- | --- | --- | --- | --- |
| **Claude Code** | `Stop` hook | `PermissionRequest` and `Notification(permission_prompt)` | `PreToolUse(AskUserQuestion)` and `Notification(elicitation_dialog)` | `StopFailure` hook | Official per-session `--settings` file with hooks; user/global settings are not modified. |
| **Gemini CLI** | `AfterAgent` hook | `Notification(ToolPermission)` | `PreToolUse(ask_user)` | Not detected reliably | Per-session private `GEMINI_CLI_HOME`; TermSwarm symlinks the original `~/.gemini` credentials/extensions/trust files and writes a merged `settings.json` with hooks. The global user settings file is not edited. Gemini's documented hook surface has no stable agent-error event, so TermSwarm does not invent one from text. |
| **Codex** | `event_msg/task_complete` in rollout JSONL | `exec_approval_request` and `apply_patch_approval_request` | `request_user_input` and `elicitation_request` | `stream_error` / `error` | Append-only transcript under `$CODEX_HOME/sessions` (normally `~/.codex/sessions`), correlated by cwd/session creation. User `config.toml` is not changed and Codex hook trust is not required. `turn_aborted` is treated as cancellation, not an error. |
| **OpenCode** | `session.execution.succeeded` | `permission.asked` | `form.created` | `session.execution.failed` | A private local V2 server plugin is loaded with `OPENCODE_CONFIG_CONTENT`; TermSwarm launches `opencode --standalone` so each session gets a private server and plugin event file. Existing `OPENCODE_CONFIG_CONTENT` keys/plugins are preserved when it is a JSON object. |

### Behavior

- Each event carries the provider, TermSwarm session token, event type, stable
  event identity and a short sanitized summary. Conversation contents, tool
  inputs, prompts, API keys and transcripts are not copied into notifications.
- Deduplication is session-scoped. Repeated hook/transcript signals with the
  same identity are delivered once; the secondary Claude notification for the
  same permission prompt does not repeat the alert while authorization is
  pending. A later turn/completion clears that pending state, allowing a new
  legitimate permission request.
- Different event types in the same session and equal event IDs in different
  sessions are handled independently. Closing a session removes its dedup
  state and withdraws tracked native notification IDs.
- Native notifications use `Gio.Notification` through the running
  `Gtk.Application` (`send_notification` / `withdraw_notification`). TermSwarm
  does not implement a second desktop notification center. Background delivery
  and notification appearance depend on the desktop environment, notification
  daemon and app permissions.
- The corresponding inner tab receives a colored dot and CSS class:
  `notify-completed` (success), `notify-interaction` (accent),
  `notify-authorization` and `notify-error` (danger tones). The sidebar row
  receives the same semantic class and dot. Accessing the session/tab or
  focusing the window clears the relevant highlight. Colors use the active
  theme's existing tokens, so all four themes remain consistent.
- The optional sound uses only `Gdk.Display.beep()` (the native desktop/GTK
  bell). There is no bundled audio file or sound-file picker because the
  lightweight native path does not provide reliable sound selection.

### Preferences

Open **Settings/Preferences → Notifications de agentes**:

- master switch for system notifications (`notifications_enabled`);
- `notify_completed`;
- `notify_authorization`;
- `notify_interaction`;
- `notify_error`;
- `notification_sound_enabled`.

Tab/sidebar highlights are part of the session UI and remain available while
the application is open even if native desktop notifications are disabled.

### Local files and privacy

For each session, TermSwarm creates private files under its runtime directory
(usually `/tmp/termswarm-*`): a hook recorder, Claude settings, a private
Gemini home with merged settings and symlinked credentials, an OpenCode plugin
and JSONL event files. Files containing event metadata are created with mode
`0600`; directories are `0700`. The official global/user configuration files of
all four agents are never edited.

## Quota bar and per-provider limitations

Agent session rows show a discrete quota bar below the name, with a
label of the usage percentage. The bar uses colors:

- green: low usage (< 50%)
- yellow: medium usage (50–75%)
- orange: high usage (75–90%)
- red: critical usage (>= 90%)
- gray (dashed): unavailable

Quota is real data per provider, shared across all sessions of that
provider. Sources:

- **Codex:** official JSON-RPC to the Codex app-server
  (`account/rateLimits/read`).
- **Claude Code:** official status line (model and rate limits).
- **Gemini CLI:** unavailable (no external API for quota).
- **OpenCode:** unavailable (no external API for quota).

No quota data is invented; when no source is available the state is
explicitly `unavailable`.

## Keyboard shortcuts

| Shortcut | Action |
| --- | --- |
| `Ctrl+Shift+T` | New terminal session |
| `Ctrl+Tab` | Next session (circular) |
| `Ctrl+Shift+Tab` | Previous session (circular) |
| `Ctrl+1`, `Ctrl+2`, `Ctrl+3` | Select the 1st, 2nd or 3rd session in the sidebar |
| `Ctrl+W` | **Contextual:** at the shell prompt, opens the close dialog; with a program in the foreground, passes the shortcut to the program |
| `Ctrl+Shift+W` | Opens the close dialog of the active session, regardless of the foreground program |
| `Ctrl+Shift+C` | Copy the selection to the clipboard and primary selection |
| `Ctrl+Shift+V` | Paste from the clipboard (with bracketed paste when supported) |
| `Ctrl+=` / `Ctrl++` | Increase font size |
| `Ctrl+-` | Decrease font size |
| `Ctrl+0` | Restore font size to 11 pt |
| `Esc` | Cancel the close dialog / inline tab rename |
| `Ctrl+Shift+E` | Split the focused terminal vertically (side by side) |
| `Ctrl+Shift+O` | Split the focused terminal horizontally (stacked) |
| `Ctrl+Shift+X` | Close the focused split pane |
| `Ctrl+Shift+M` | Maximize (zoom) the focused pane; press again to restore the original split |
| `Ctrl+Shift+J` / `Ctrl+Shift+K` | Move focus to the next / previous split pane |
| `Ctrl+Shift+N` | New inner tab in the active session |
| `Ctrl+PageUp` / `Ctrl+PageDown` | Previous / next inner tab (cyclic) |
| `Ctrl+Shift+F4` | Close the active inner tab (anchor tab protected) |
| `Ctrl+Shift+R` | Rename the active inner tab inline |
| `Ctrl+Shift+P` | Open the Command Palette |

Split panes and inner tabs are independent: each tab keeps its own split
tree, processes and layout. All shortcuts require the `Ctrl` modifier;
`Alt` disables the window shortcut handler so combinations can reach TUIs.

### Pane zoom (maximize a panel temporarily)

When a tab contains split panes, the focused pane can be temporarily
maximized to occupy the entire terminal content area with
`Ctrl+Shift+M`. The other panes are hidden, not closed:

- no terminal, PTY, shell or process is destroyed or recreated;
- the original binary split tree and every divider ratio stay untouched;
- terminal content, scrollback and running processes continue normally;
- the zoom belongs to that inner tab — switching tabs shows each tab's own
  presentation, and returning restores the zoomed view;
- the zoom state is transient and is never written to `workspace.json`.

While zoomed, a discreet floating pill appears at the top of the terminal
area with the current state and a **Restaurar painéis** button. The original
division can be restored in any of these ways:

1. press `Ctrl+Shift+M` again;
2. click **Restaurar painéis** in the floating pill;
3. open the Command Palette (`Ctrl+Shift+P`) and run **Restaurar painéis**;
4. right-click the pane and choose **Restaurar painéis**.

The Command Palette exposes two contextual commands: **Maximizar painel**
(only when the active tab has multiple panes and no zoom is active) and
**Restaurar painéis** (only while a pane is zoomed). The same actions are
available in the terminal context menu. Splitting a pane while zoomed first
restores the original division and only then creates the new split, so the
normal `PaneTree` logic and ratios are preserved. Closing the zoomed pane
clears the temporary zoom state automatically; if it was the only auxiliary
pane, the workspace collapses back to the single terminal. With a single
pane the zoom command is a no-op.

## Command Palette

Press `Ctrl+Shift+P` to open the Command Palette as a compact overlay centered
over the current window, without replacing or rebuilding the main interface.
The search field receives focus automatically and filters commands in real
time, case- and accent-insensitively, by command name, description, category,
keywords and shortcut (for example `tema`, `dividir`, `configurações` or
`Ctrl+Shift+E`). Results show the command name, short description, a discrete
category label and keycaps for the configured shortcut; commands without a
dedicated shortcut are also available. If nothing matches, an empty state is
shown instead of leaving a stale selection.

Navigation uses `↑`/`↓` (also `Page Up`/`Page Down` and `Tab`/`Shift+Tab`),
`Enter` executes the selected command and `Esc`, clicking outside or a
successful execution closes the palette. Keyboard focus returns to the
previous widget (normally the active terminal) or to the appropriate
component after the command runs. While the palette is open, global shortcuts
and navigation keys do not leak to the terminal.

Commands are grouped into the required categories: **Terminal**, **Abas**,
**Painéis**, **Agentes**, **Workspaces**, **Aparência** and
**Configurações**. The catalog comes from `src/ui/shortcut_registry.py`, so
the palette and the Keyboard Shortcuts center share the same metadata and
shortcut definitions; changing an existing shortcut there updates both
places. Only actions that already exist in TermSwarm are exposed, and
context-dependent commands (session/tab focus, close tab, split and zoom
panes, copy/clear/focus terminal, installed agents, save workspace, themes,
preferences and shortcuts) are hidden when unavailable in the current
context. In particular, **Maximizar painel** appears only for a tab with
multiple panes and no active zoom, while **Restaurar painéis** appears only
while a pane is zoomed; both reuse the same zoom state and `Ctrl+Shift+M`
toggle described in [Pane zoom](#pane-zoom-maximize-a-panel-temporarily).
Executing a command dispatches to the existing callback, runs once and
handles errors without duplicating actions.

## Available settings

## Available settings

Preferences are stored in `~/.config/termswarm/settings.json` (or
`$XDG_CONFIG_HOME/termswarm/settings.json`), written atomically, for example:

```json
{
  "sidebar_width": 264,
  "font_family": "JetBrains Mono",
  "font_size": 11,
  "scrollback_lines": 10000,
  "window_width": 1120,
  "window_height": 720,
  "window_maximized": false,
  "dont_show_close_confirmation": false,
  "confirm_terminal_deletion": true,
  "theme_name": "default",
  "restore_workspace": true,
  "notifications_enabled": true,
  "notify_completed": true,
  "notify_authorization": true,
  "notify_interaction": true,
  "notify_error": true,
  "notification_sound_enabled": true
}
```

Invalid or out-of-range values are normalized on read. No session,
PID or command information is stored in `settings.json`. The workspace
organization (sessions, tabs, split trees, ratios, directories, agents,
custom titles and active selections) lives in a separate versioned
`workspace.json`; no terminal output or command history is stored.
`font_family` is validated and applied from the JSON.

## Project directory structure

```
app.py                      entry point executable
install.sh                  install/uninstall script (per-user)
packaging/termswarm.desktop desktop entry model
requirements.txt            runtime dependencies (system packages)
requirements-dev.txt       pytest (tests only)
pytest.ini                  pytest configuration
src/
  main.py                   CLI, checks for root/DISPLAY/GI
  application.py           Gtk.Application, Unix signals, CSS, runtime dir
  paths.py / version.py    paths and version
  config/
    settings.py             Settings, defaults, validation and limits
    storage.py             atomic JSON read/write of preferences
  agents/
    events.py               normalized agent events, parsers and deduplication
    notification_hooks.py   private Claude/Gemini hooks and OpenCode plugin
    runtime.py              session lifecycle, quota/model watchers and events
  terminal/
    shell_integration.py    environment, bash rcfile, zsh shim
    terminal_session.py     VTE widget, PTY, OSC 7, cwd fallback, fg check
    session_manager.py      creation, numbering, selection, closing, shutdown
    process_manager.py      collect and terminate asynchronously via /proc + GLib
    cwd_tracker.py          OSC 7 parser and formatting with ~
  ui/
    main_window.py          window, header, shortcuts, palette overlay, closing
    command_palette.py      Command Palette overlay widget (search/navigation)
    shortcut_registry.py    central command/shortcut metadata and availability
    shortcuts_window.py     searchable Keyboard Shortcuts center
    preferences.py          preferences dialog, themes and notification options
    notifications.py        Gio.Notification bridge and native bell control
    sidebar.py / session_item.py  session list, rows, activity/notification dots
    terminal_view.py        terminal page with VTE, scrollbar and context menu
    pane_tree.py / split_view.py  split tree model and GTK renderer
    tab_strip.py            inner-tab bar with inline rename
    dialogs.py              confirm/close dialogs and errors
    theme.py / icons.py     CSS loading and cached SVG icon loading
  resources/
    styles/theme.css       dark/purple theme
    icons/*.svg            icons (plus, sidebar, terminal, trash, ...)
tests/                       automated tests (pytest)
assets/                     logo and agent brand images (swarm_logo.jpeg, codex.png, claude.webp, gemini.png, opencode.png)
```

## Running the tests

```bash
python3 -m pip install --user -r requirements-dev.txt   # if pytest is not installed
python3 -m pytest
```

Last run result:

```
456 passed, 1 skipped in 139.54s
```

The skipped test is the zsh rcfile syntax test, which only runs if
`zsh` is installed. The tests use only the standard library
(plus, `pty`, `subprocess`, `signal`) plus the PyGObject/GLib
bindings already needed to run TermSwarm.

## Known limitations

- Workspace restoration recreates the environment organization (sessions,
  tabs, splits, proportions, directories, agents, custom titles and active
  tab/panel/session), but does not keep running processes alive or restore
  scrollback/command history. Configured agents are reopened only when their
  CLI is installed; otherwise the session opens as a normal terminal with a
  notice. Restoration can be disabled in Preferences → **Workspaces**.
- No plugins, own editor, API keys, chat or automatic renaming of
  terminals.
- The Command Palette only exposes actions that already exist in the
  application. There is no manual workspace restore action (restoration is
  automatic on startup and workspace saving is available from the palette);
  the palette does not add features beyond the callbacks wired in
  `MainWindow`. Pane zoom is a temporary, per-tab presentation state: it is
  not persisted in `workspace.json` and reopening TermSwarm always starts
  from the normal restored layout.
- The number shortcuts select the 1st, 2nd or 3rd session in the
  sidebar list; later sessions are reachable via the sidebar,
  `Ctrl+Tab` and `Ctrl+Shift+Tab`.
- Current directory tracking and process termination rely on
  `/proc` on Linux.
- Model detection for OpenCode is not implemented (see
  [Creating sessions](#creating-sessions-of-codex-claude-code-gemini-cli-and-opencode)).
- Agent notifications depend on the signals officially exposed by each CLI.
  Gemini does not provide a stable structured error hook in the installed
  version, so error notifications are intentionally omitted for Gemini rather
  than inferred from output text. Desktop notification delivery, action
  buttons and persistence in the system notification center depend on the
  host desktop environment and its notification daemon.
- OpenCode notification events use a generated private plugin and
  `opencode --standalone`; this isolates the event stream per TermSwarm session
  but does not extend OpenCode's public plugin system to user plugins.

## Roadmap

**Already implemented** (see above for details): independent shell
sessions, sidebar with collapse, New Tab menu with Codex, Claude
Code, Gemini CLI and OpenCode, per-agent visual identity (real brand
images), model detection for Codex/Claude/Gemini, quota bars with
real per-provider data, activity indicators, process termination
protocol, persisted visual settings and automatic workspace restoration.

**Planned / future work** (not yet implemented):

- Plugin system.
- Pure Wayland support.
- OpenCode model detection (e.g., reading its configuration; no
  reliable CLI command exists today).
- Quota for OpenCode (no external API currently).

## Contributing and license

No license file is currently present in this repository.
Issues and pull requests are welcome; please run the test suite
(`python3 -m pytest`) before submitting.
