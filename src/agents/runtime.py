"""Runtime dos agentes: preparo de sessão, modelo e quota em background."""

from __future__ import annotations

import json
import logging
import os
import shlex
import signal
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

import gi

gi.require_version("GLib", "2.0")
from gi.repository import GLib, GObject  # noqa: E402

from agents.claude_status import write_claude_session_files  # noqa: E402
from agents.collectors import (  # noqa: E402
    CodexFetchResult,
    fetch_codex_rate_limits,
)
from agents.events import (  # noqa: E402
    AUTHORIZATION_RESOLVED,
    AgentEvent,
    EventDeduplicator,
    JsonlEventWatcher,
)
from agents.models import (  # noqa: E402
    CodexModelWatcher,
    GeminiModelWatcher,
    format_codex_model,
    format_gemini_model,
)
from agents.notification_hooks import (  # noqa: E402
    claude_hooks_config,
    create_session_event_file,
    gemini_hooks_config,
    opencode_config_env,
    prepare_gemini_private_home,
    write_opencode_plugin,
    write_recorder_script,
)
from agents.quota import (  # noqa: E402
    CLAUDE_SOURCE,
    CODEX_SOURCE,
    GEMINI_QUOTA_MESSAGE,
    GEMINI_REFRESH_HINT,
    GEMINI_SOURCE,
    OPENCODE_QUOTA_MESSAGE,
    OPENCODE_SOURCE,
    ClaudeStatus,
    QuotaSnapshot,
    parse_claude_status_payload,
    prune_expired,
    sanitize_model_id,
)
from agents.specs import AGENTS_BY_ID, AgentSpec  # noqa: E402

log = logging.getLogger(__name__)

# Cache/agendamento da quota do Codex (consulta oficial via app-server).
CODEX_TTL_S = 120.0
CODEX_ACTIVITY_DEBOUNCE_S = 2.0
CODEX_MIN_ACTIVITY_INTERVAL_S = 30.0
CODEX_STALE_MAX_S = 300.0
CODEX_FAILURE_BACKOFFS_S = (60.0, 120.0, 300.0)
CODEX_LOADING_MESSAGE = "Consultando a quota do Codex…"
CLAUDE_LOADING_MESSAGE = "Aguardando a status line oficial do Claude Code…"
CLAUDE_WAITING_MESSAGE = (
    "Aguardando a primeira resposta do Claude Code para obter a quota da conta."
)
CLAUDE_NO_WINDOWS_MESSAGE = (
    "O Claude Code não informou janelas de quota (conta sem assinatura/gateway "
    "ou dados ainda indisponíveis)."
)
CODEX_REFRESH_HINT = (
    "Atualização automática a cada 2 min; ao detectar atividade, com debounce "
    "de 2 s e no máximo a cada 30 s."
)
CLAUDE_REFRESH_HINT = (
    "Atualizada pela status line oficial do Claude Code; verificação local a "
    "cada 1 s e ao detectar atividade."
)

TICK_INTERVAL_MS = 1000
CLAUDE_CACHE_MAX_BYTES = 256_000


@dataclass
class PreparedAgent:
    """Dados prontos para iniciar uma sessão de agente."""

    spec: AgentSpec
    provider: str
    command: str
    claude_cache_path: Path | None = None
    claude_settings_path: Path | None = None
    claude_script_path: Path | None = None
    gemini_session_id: str | None = None
    model_watcher: Any | None = None
    event_watcher: Any | None = None
    event_path: Path | None = None
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class _SessionEntry:
    session: Any
    spec: AgentSpec
    prepared: PreparedAgent
    activity_handler: int | None = None
    claude_signature: tuple[int, int] | None = None
    claude_last_check: float = 0.0
    watcher_last_check: float = 0.0
    event_watcher: Any | None = None
    event_last_check: float = 0.0


class AgentRuntime(GObject.GObject):
    """Coordena sessões de agente, modelos e quota compartilhada por provedor."""

    __gtype_name__ = "TermSwarmAgentRuntime"

    __gsignals__ = {
        "quota-changed": (GObject.SignalFlags.RUN_LAST, None, (str, object)),
        "agent-event": (GObject.SignalFlags.RUN_LAST, None, (object,)),
    }

    def __init__(
        self,
        runtime_dir: os.PathLike[str] | str,
        *,
        home: str | None = None,
        env: Mapping[str, str] | None = None,
        codex_fetch: Callable[..., CodexFetchResult] = fetch_codex_rate_limits,
        wall_clock: Callable[[], float] = time.time,
        mono_clock: Callable[[], float] = time.monotonic,
        tick_ms: int = TICK_INTERVAL_MS,
        start_timer: bool = True,
    ) -> None:
        super().__init__()
        self.runtime_dir = Path(runtime_dir)
        self.home = os.path.expanduser(home) if home else os.path.expanduser("~")
        self._env = dict(os.environ if env is None else env)
        self._codex_fetch = codex_fetch
        self._wall_clock = wall_clock
        self._mono_clock = mono_clock
        self._tick_ms = max(50, int(tick_ms))

        self._sessions: dict[str, _SessionEntry] = {}
        self._snapshots: dict[str, QuotaSnapshot] = {}
        self._claimed_codex: set[str] = set()
        self._event_deduplicator = EventDeduplicator()

        self._codex_inflight = False
        self._codex_last_attempt: float | None = None
        self._codex_next_attempt_at = 0.0
        self._codex_failure_count = 0
        self._codex_last_error: str | None = None
        self._worker_thread: threading.Thread | None = None

        self._cancel_event = threading.Event()
        self._procs_lock = threading.Lock()
        self._active_procs: set[Any] = set()
        self._generation = 0
        self._stopped = False
        self._tick_source = 0
        if start_timer:
            self._tick_source = GLib.timeout_add(self._tick_ms, self._on_tick)

    # ------------------------------------------------------------ utilidades
    def _codex_sessions_dir(self) -> Path:
        codex_home = self._env.get("CODEX_HOME")
        if codex_home:
            base = Path(os.path.expanduser(codex_home))
        else:
            base = Path(self.home) / ".codex"
        return base / "sessions"

    def find_executable(self, spec: AgentSpec) -> str | None:
        # Descoberta robusta e única (PATH do ambiente + diretórios comuns e
        # gerenciadores de versão), compartilhada com AgentSpec.  O PATH do
        # processo gráfico costuma não incluir o nvm do shell interativo.
        from agents.discovery import find_agent_executable

        return find_agent_executable(
            spec.command, env=self._env, home=self.home
        )

    def is_installed(self, spec: AgentSpec) -> bool:
        return self.find_executable(spec) is not None

    def active_provider_count(self, provider: str) -> int:
        return sum(
            1 for entry in self._sessions.values() if entry.spec.provider == provider
        )

    # ------------------------------------------------------------- snapshots
    def current_snapshot(self, provider: str) -> QuotaSnapshot:
        snapshot = self._snapshots.get(provider)
        if snapshot is not None:
            return snapshot
        if provider == "gemini":
            return QuotaSnapshot.unavailable(
                "gemini", GEMINI_QUOTA_MESSAGE, source=GEMINI_SOURCE
            )
        if provider == "claude":
            return QuotaSnapshot.loading(
                "claude", CLAUDE_LOADING_MESSAGE, source=CLAUDE_SOURCE
            )
        if provider == "codex":
            return QuotaSnapshot.loading(
                "codex", CODEX_LOADING_MESSAGE, source=CODEX_SOURCE
            )
        if provider == "opencode":
            return QuotaSnapshot.unavailable("opencode", OPENCODE_QUOTA_MESSAGE)
        return QuotaSnapshot.unavailable(provider, "Quota da conta indisponível.")

    def quota_refresh_hint(self, provider: str) -> str:
        if provider == "codex":
            return CODEX_REFRESH_HINT
        if provider == "claude":
            return CLAUDE_REFRESH_HINT
        if provider == "gemini":
            return GEMINI_REFRESH_HINT
        return ""

    def _set_snapshot(self, snapshot: QuotaSnapshot, *, emit: bool = True) -> bool:
        previous = self._snapshots.get(snapshot.provider)
        if previous == snapshot:
            return False
        self._snapshots[snapshot.provider] = snapshot
        if emit and not self._stopped:
            self.emit("quota-changed", snapshot.provider, snapshot)
        return True

    # --------------------------------------------------------------- preparo
    def prepare_session(
        self, spec: AgentSpec, token: str, cwd: str
    ) -> PreparedAgent:
        """Prepara arquivos temporários e o comando real da sessão de agente."""
        now_wall = self._wall_clock()
        if spec.provider == "codex":
            watcher = CodexModelWatcher(
                cwd,
                since=now_wall,
                sessions_dir=self._codex_sessions_dir(),
                claimed=self._claimed_codex,
            )
            return PreparedAgent(
                spec=spec,
                provider=spec.provider,
                command=shlex.quote(spec.command),
                model_watcher=watcher,
            )
        if spec.provider == "claude":
            event_path = create_session_event_file(self.runtime_dir, token)
            recorder = write_recorder_script(self.runtime_dir)
            hooks = claude_hooks_config(
                recorder, event_path, python_executable=sys.executable
            )
            files = write_claude_session_files(
                self.runtime_dir / "agents",
                token,
                python_executable=sys.executable,
                extra_settings={"hooks": hooks},
            )
            command = (
                f"{shlex.quote(spec.command)} --settings "
                f"{shlex.quote(str(files.settings_path))}"
            )
            return PreparedAgent(
                spec=spec,
                provider=spec.provider,
                command=command,
                claude_cache_path=files.cache_path,
                claude_settings_path=files.settings_path,
                claude_script_path=files.script_path,
                event_watcher=JsonlEventWatcher(event_path, "claude"),
                event_path=event_path,
            )
        if spec.provider == "gemini":
            session_id = str(uuid.uuid4())
            event_path = create_session_event_file(self.runtime_dir, token)
            recorder = write_recorder_script(self.runtime_dir)
            hooks = gemini_hooks_config(
                recorder, event_path, python_executable=sys.executable
            )
            original_home = self._env.get("HOME") or self.home
            gemini_home, _settings = prepare_gemini_private_home(
                self.runtime_dir, token, original_home, hooks
            )
            watcher = GeminiModelWatcher(
                session_id,
                since=now_wall,
                tmp_dir=gemini_home / ".gemini" / "tmp",
            )
            command = (
                f"{shlex.quote(spec.command)} --session-id "
                f"{shlex.quote(session_id)}"
            )
            return PreparedAgent(
                spec=spec,
                provider=spec.provider,
                command=command,
                gemini_session_id=session_id,
                model_watcher=watcher,
                event_watcher=JsonlEventWatcher(event_path, "gemini"),
                event_path=event_path,
                env={"GEMINI_CLI_HOME": str(gemini_home)},
            )
        if spec.provider == "opencode":
            event_path = create_session_event_file(self.runtime_dir, token)
            plugin_dir = write_opencode_plugin(
                self.runtime_dir, token, event_path
            )
            env = opencode_config_env(
                plugin_dir,
                existing_config_content=self._env.get("OPENCODE_CONFIG_CONTENT"),
            )
            # --standalone garante um servidor privado por sessão; sem isso o
            # serviço em background pode compartilhar o plugin e suas options.
            command = f"{shlex.quote(spec.command)} --standalone"
            return PreparedAgent(
                spec=spec,
                provider=spec.provider,
                command=command,
                event_watcher=JsonlEventWatcher(event_path, "opencode"),
                event_path=event_path,
                env=env,
            )
        return PreparedAgent(spec=spec, provider=spec.provider, command=shlex.quote(spec.command))

    # ---------------------------------------------------------------- sessões
    def attach_session(self, session: Any, prepared: PreparedAgent) -> None:
        if self._stopped:
            return
        entry = _SessionEntry(
            session=session,
            spec=prepared.spec,
            prepared=prepared,
            event_watcher=prepared.event_watcher,
        )
        self._sessions[session.token] = entry

        handler = session.connect("activity", self._on_session_activity)
        entry.activity_handler = handler

        provider = prepared.provider
        if provider not in self._snapshots:
            if provider == "codex":
                self._set_snapshot(
                    QuotaSnapshot.loading(
                        "codex", CODEX_LOADING_MESSAGE, source=CODEX_SOURCE
                    ),
                    emit=False,
                )
            elif provider == "claude":
                self._set_snapshot(
                    QuotaSnapshot.loading(
                        "claude", CLAUDE_LOADING_MESSAGE, source=CLAUDE_SOURCE
                    ),
                    emit=False,
                )
            elif provider == "gemini":
                self._set_snapshot(
                    QuotaSnapshot.unavailable(
                        "gemini", GEMINI_QUOTA_MESSAGE, source=GEMINI_SOURCE
                    ),
                    emit=False,
                )
            elif provider == "opencode":
                self._set_snapshot(
                    QuotaSnapshot.unavailable(
                        "opencode", OPENCODE_QUOTA_MESSAGE, source=OPENCODE_SOURCE
                    ),
                    emit=False,
                )

        now_mono = self._mono_clock()
        now_wall = self._wall_clock()
        if provider == "codex":
            snapshot = self._snapshots.get("codex")
            age = (
                now_wall - snapshot.fetched_at
                if snapshot is not None
                and snapshot.is_ok
                and snapshot.fetched_at is not None
                else None
            )
            needs_fetch = age is None or age > CODEX_MIN_ACTIVITY_INTERVAL_S
            if (
                needs_fetch
                and not self._codex_inflight
                and self._codex_failure_count == 0
                and (
                    self._codex_last_attempt is None
                    or now_mono - self._codex_last_attempt >= CODEX_MIN_ACTIVITY_INTERVAL_S
                )
            ):
                self._codex_next_attempt_at = now_mono
            self._maybe_start_codex_fetch(now_mono)
        elif provider == "claude":
            self._check_claude_entry(entry, now_mono, now_wall)

    def detach_session(self, session: Any) -> None:
        token = getattr(session, "token", None)
        self._event_deduplicator.remove_session(str(token or ""))
        entry = self._sessions.pop(token, None)
        if entry is None:
            return
        if entry.activity_handler is not None:
            try:
                session.disconnect(entry.activity_handler)
            except (TypeError, ValueError):
                pass
            entry.activity_handler = None
        if entry.spec.provider == "claude" and self.active_provider_count("claude") == 0:
            # Sem sessões Claude ativas, evita reaproveitar um retrato antigo
            # na próxima sessão (a status line nova fornecerá dados frescos).
            self._snapshots.pop("claude", None)

    # ------------------------------------------------------------- atividade
    def _on_session_activity(self, session: Any) -> None:
        self.note_activity(session)

    def note_activity(self, session: Any) -> None:
        if self._stopped:
            return
        entry = self._sessions.get(getattr(session, "token", None))
        if entry is None:
            return
        now_mono = self._mono_clock()
        now_wall = self._wall_clock()

        if entry.prepared.claude_cache_path is not None:
            if now_mono - entry.claude_last_check >= 0.25:
                self._check_claude_entry(entry, now_mono, now_wall)
        if entry.prepared.model_watcher is not None:
            if now_mono - entry.watcher_last_check >= 0.5:
                self._poll_watcher(entry)
        if entry.event_watcher is not None:
            if now_mono - entry.event_last_check >= 0.25:
                self._poll_event_watcher(entry)

        if entry.spec.provider == "codex":
            if (
                not self._codex_inflight
                and self._codex_failure_count == 0
                and self._codex_last_attempt is not None
                and now_mono - self._codex_last_attempt >= CODEX_MIN_ACTIVITY_INTERVAL_S
                and self.active_provider_count("codex") > 0
            ):
                self._codex_next_attempt_at = min(
                    self._codex_next_attempt_at,
                    now_mono + CODEX_ACTIVITY_DEBOUNCE_S,
                )

    # ------------------------------------------------------------- loop/tick
    def _on_tick(self) -> bool:
        if self._stopped:
            return False
        self._tick_body()
        return True

    def _tick_body(self) -> None:
        if self._stopped:
            return
        now_mono = self._mono_clock()
        now_wall = self._wall_clock()

        for entry in list(self._sessions.values()):
            if entry.prepared.claude_cache_path is not None:
                self._check_claude_entry(entry, now_mono, now_wall)
            if entry.prepared.model_watcher is not None:
                self._poll_watcher(entry)
            if entry.event_watcher is not None:
                self._poll_event_watcher(entry)

        # Janelas cujo reset já passou não devem continuar exibindo o valor antigo.
        for provider in ("codex", "claude"):
            snapshot = self._snapshots.get(provider)
            if snapshot is None or not snapshot.is_ok:
                continue
            pruned = prune_expired(snapshot, now_wall)
            if pruned != snapshot:
                self._set_snapshot(pruned)
                if (
                    provider == "codex"
                    and self._codex_failure_count == 0
                    and not self._codex_inflight
                    and self.active_provider_count("codex") > 0
                ):
                    self._codex_next_attempt_at = min(
                        self._codex_next_attempt_at, now_mono
                    )

        # Dado antigo demais após falhas de atualização deixa de ser confiável.
        codex_snapshot = self._snapshots.get("codex")
        if (
            codex_snapshot is not None
            and codex_snapshot.is_ok
            and codex_snapshot.fetched_at is not None
            and now_wall - codex_snapshot.fetched_at > CODEX_STALE_MAX_S
            and self._codex_last_error
            and not self._codex_inflight
        ):
            self._set_snapshot(
                QuotaSnapshot.unavailable(
                    "codex",
                    "Não foi possível atualizar a quota do Codex recentemente: "
                    f"{self._codex_last_error}.",
                    source=CODEX_SOURCE,
                )
            )

        self._maybe_start_codex_fetch(now_mono)

    # --------------------------------------------------------------- modelos
    def _poll_watcher(self, entry: _SessionEntry) -> None:
        entry.watcher_last_check = self._mono_clock()
        watcher = entry.prepared.model_watcher
        if watcher is None:
            return
        try:
            model_id = watcher.poll()
        except Exception:  # pragma: no cover - leitura defensiva de arquivos
            log.debug("Falha ao ler modelo de %s", entry.session.token, exc_info=True)
            return
        self._drain_watcher_events(entry, watcher)
        if not model_id:
            return
        cleaned = sanitize_model_id(model_id)
        if cleaned is None:
            return
        if entry.spec.provider == "gemini":
            display = format_gemini_model(cleaned) or cleaned
        elif entry.spec.provider == "codex":
            display = format_codex_model(cleaned) or cleaned
        else:
            display = cleaned
        self._apply_model(entry, cleaned, display)

    def _drain_watcher_events(self, entry: _SessionEntry, watcher: Any) -> None:
        drain = getattr(watcher, "drain_events", None)
        if drain is None:
            return
        try:
            events = drain()
        except Exception:  # pragma: no cover - parsing defensivo
            log.debug("Falha ao ler eventos do watcher", exc_info=True)
            return
        for event in events or []:
            self._receive_event(entry, event)

    def _poll_event_watcher(self, entry: _SessionEntry) -> None:
        entry.event_last_check = self._mono_clock()
        watcher = entry.event_watcher or entry.prepared.event_watcher
        if watcher is None:
            return
        try:
            events = watcher.poll()
        except Exception:  # pragma: no cover - leitura defensiva de arquivos
            log.debug(
                "Falha ao ler eventos de notificação de %s",
                entry.session.token,
                exc_info=True,
            )
            return
        for event in events or []:
            self._receive_event(entry, event)

    def _receive_event(self, entry: _SessionEntry, event: AgentEvent) -> None:
        if self._stopped:
            return
        token = str(getattr(entry.session, "token", "") or "")
        provider = entry.spec.provider
        # AgentEvent é frozen, mas o token da sessão TermSwarm só é conhecido
        # no momento do recebimento (parsers são compartilhados por arquivo).
        if not event.session_token:
            object.__setattr__(event, "session_token", token)
        if not event.provider or event.provider == "unknown":
            object.__setattr__(event, "provider", provider)

        if event.kind == AUTHORIZATION_RESOLVED:
            self._event_deduplicator.clear_authorization(token)
            return
        if not self._event_deduplicator.accept(token, event):
            return
        self.emit("agent-event", event)

    def _apply_model(
        self, entry: _SessionEntry, model_id: str | None, display: str | None
    ) -> None:
        session = entry.session
        if getattr(session, "model_id", None) == model_id and getattr(
            session, "model_display", None
        ) == display:
            return
        setter = getattr(session, "set_model", None)
        if setter is None:
            return
        try:
            setter(model_id, display)
        except Exception:  # pragma: no cover - sessão já destruída
            log.debug("Falha ao atualizar modelo da sessão", exc_info=True)

    def _check_claude_entry(
        self, entry: _SessionEntry, now_mono: float, now_wall: float
    ) -> None:
        entry.claude_last_check = now_mono
        path = entry.prepared.claude_cache_path
        if path is None:
            return
        try:
            stat = path.stat()
        except OSError:
            return
        if stat.st_size <= 0 or stat.st_size > CLAUDE_CACHE_MAX_BYTES:
            return
        signature = (stat.st_mtime_ns, stat.st_size)
        if signature == entry.claude_signature:
            return
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError, TypeError):
            return
        entry.claude_signature = signature
        status: ClaudeStatus = parse_claude_status_payload(data)

        if status.model_label:
            label = status.model_label
            self._apply_model(entry, status.model_id or label, label)

        if status.windows:
            snapshot = QuotaSnapshot.ok(
                "claude",
                status.windows,
                source=CLAUDE_SOURCE,
                fetched_at=now_wall,
            )
            self._set_snapshot(snapshot)
        elif status.has_rate_limits:
            current = self._snapshots.get("claude")
            if current is None or not current.is_ok:
                self._set_snapshot(
                    QuotaSnapshot.unavailable(
                        "claude", CLAUDE_NO_WINDOWS_MESSAGE, source=CLAUDE_SOURCE
                    )
                )
        else:
            current = self._snapshots.get("claude")
            if current is None or not current.is_ok:
                self._set_snapshot(
                    QuotaSnapshot.unavailable(
                        "claude", CLAUDE_WAITING_MESSAGE, source=CLAUDE_SOURCE
                    )
                )

    # ------------------------------------------------------------ codex quota
    def _register_process(self, proc: Any | None) -> None:
        with self._procs_lock:
            if proc is None:
                self._active_procs.clear()
            else:
                self._active_procs.add(proc)

    def _maybe_start_codex_fetch(self, now_mono: float) -> None:
        if self._stopped or self._codex_inflight:
            return
        if self.active_provider_count("codex") == 0:
            return
        if now_mono < self._codex_next_attempt_at:
            return

        spec = AGENTS_BY_ID["codex"]
        executable = self.find_executable(spec)
        if executable is None:
            self._codex_last_attempt = now_mono
            self._codex_failure_count += 1
            self._codex_last_error = "Codex CLI não encontrado no PATH"
            self._codex_next_attempt_at = now_mono + CODEX_FAILURE_BACKOFFS_S[0]
            self._set_snapshot(
                QuotaSnapshot.unavailable(
                    "codex",
                    "Codex CLI não encontrado no PATH; não é possível consultar a quota.",
                    source=CODEX_SOURCE,
                )
            )
            return

        self._codex_inflight = True
        self._codex_last_attempt = now_mono
        generation = self._generation
        thread = threading.Thread(
            target=self._codex_worker,
            args=(generation, executable),
            name="termswarm-codex-quota",
            daemon=True,
        )
        self._worker_thread = thread
        thread.start()

    def _codex_worker(self, generation: int, executable: str) -> None:
        try:
            result = self._codex_fetch(
                executable,
                cancel_event=self._cancel_event,
                on_process=self._register_process,
            )
            if not isinstance(result, CodexFetchResult):
                result = CodexFetchResult(error="resposta inválida do coletor")
        except Exception:
            log.debug("Erro no coletor de quota do Codex", exc_info=True)
            result = CodexFetchResult(error="erro inesperado ao consultar o Codex")
        try:
            GLib.idle_add(self._deliver_codex_result, generation, result)
        except Exception:  # pragma: no cover - contexto GLib indisponível
            pass

    def _deliver_codex_result(
        self, generation: int, result: CodexFetchResult
    ) -> bool:
        self._codex_inflight = False
        if self._stopped or generation != self._generation:
            return False
        now_mono = self._mono_clock()
        now_wall = self._wall_clock()
        if result.error is None and result.windows:
            self._codex_failure_count = 0
            self._codex_last_error = None
            self._codex_next_attempt_at = now_mono + CODEX_TTL_S
            self._set_snapshot(
                QuotaSnapshot.ok(
                    "codex",
                    tuple(result.windows),
                    source=CODEX_SOURCE,
                    fetched_at=now_wall,
                )
            )
            return False

        error = result.error or "nenhuma janela de quota retornada"
        self._codex_failure_count += 1
        self._codex_last_error = error
        index = min(self._codex_failure_count - 1, len(CODEX_FAILURE_BACKOFFS_S) - 1)
        self._codex_next_attempt_at = now_mono + CODEX_FAILURE_BACKOFFS_S[index]
        current = self._snapshots.get("codex")
        fresh_existing = (
            current is not None
            and current.is_ok
            and current.fetched_at is not None
            and (now_wall - current.fetched_at) <= CODEX_STALE_MAX_S
            and prune_expired(current, now_wall) == current
        )
        if not fresh_existing:
            self._set_snapshot(
                QuotaSnapshot.unavailable(
                    "codex",
                    f"Não foi possível obter a quota do Codex: {error}.",
                    source=CODEX_SOURCE,
                )
            )
        return False

    # --------------------------------------------------------------- limpeza
    def shutdown(self) -> None:
        """Para timers, watchers e qualquer app-server em execução."""
        if self._stopped:
            return
        self._stopped = True
        self._generation += 1
        if self._tick_source:
            try:
                GLib.source_remove(self._tick_source)
            except Exception:
                pass
            self._tick_source = 0
        self._cancel_event.set()
        with self._procs_lock:
            procs = list(self._active_procs)
            self._active_procs.clear()
        for proc in procs:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                try:
                    proc.kill()
                except OSError:
                    pass
        for entry in list(self._sessions.values()):
            if entry.activity_handler is not None:
                try:
                    entry.session.disconnect(entry.activity_handler)
                except (TypeError, ValueError):
                    pass
                entry.activity_handler = None
        self._sessions.clear()
        self._event_deduplicator.clear()
