"""Encerramento controlado dos processos de cada sessão.

Cada shell inicia em uma sessão própria (o VTE o torna líder de sessão e de
grupo de processos) e recebe a variável de ambiente
``TERMSWARM_SESSION_ID=<token>``, herdada por todos os descendentes.  Assim,
um processo pertencente a uma sessão é identificado por qualquer um destes
critérios, sem depender de ``tmux`` ou de um grupo de processos externo:

* é o próprio shell da sessão (PID + horário de início conferidos);
* é descendente do shell;
* compartilha a sessão/grupo de processos do shell;
* herdou a variável ``TERMSWARM_SESSION_ID`` com o token da sessão (cobre
  processos que fizeram ``setsid`` ou foram adotados pelo init).

O encerramento envia SIGTERM a todos, aguarda um período de carência
reavaliando a árvore a cada ciclo (processos criados durante o encerramento
também são incluídos) e, ao final, envia SIGHUP ao shell principal e SIGKILL
a quem ainda restar.  Nada é encerrado fora do conjunto de processos da
sessão.
"""

from __future__ import annotations

import logging
import os
import signal
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Mapping, Sequence

from gi.repository import GLib

log = logging.getLogger(__name__)

SESSION_ENV_VAR = "TERMSWARM_SESSION_ID"

DEFAULT_GRACE_MS = 2000
DEFAULT_KILL_WAIT_MS = 1000
DEFAULT_POLL_MS = 50


@dataclass(frozen=True)
class ProcInfo:
    """Campos relevantes de ``/proc/<pid>/stat``."""

    pid: int
    comm: str
    state: str
    ppid: int
    pgrp: int
    session: int
    start_time: int


@dataclass(frozen=True)
class TerminationResult:
    """Resultado de um encerramento assíncrono."""

    forced: bool
    remaining: tuple[int, ...]
    duration_ms: int


def read_proc(pid: int, proc_root: str = "/proc") -> ProcInfo | None:
    """Lê ``/proc/<pid>/stat``; retorna ``None`` se o processo não existir."""
    try:
        with open(f"{proc_root}/{pid}/stat", "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    left = data.find(b"(")
    right = data.rfind(b")")
    if left < 0 or right < 0 or right <= left:
        return None
    comm = data[left + 1 : right].decode("utf-8", "replace")
    fields = data[right + 2 :].split()
    # fields[0] = estado (campo 3), [1] = ppid (4), [2] = pgrp (5),
    # [3] = session (6), [19] = starttime (22).
    if len(fields) < 20:
        return None
    try:
        return ProcInfo(
            pid=pid,
            comm=comm,
            state=fields[0].decode("ascii", "replace"),
            ppid=int(fields[1]),
            pgrp=int(fields[2]),
            session=int(fields[3]),
            start_time=int(fields[19]),
        )
    except (ValueError, IndexError):
        return None


def process_start_time(pid: int, proc_root: str = "/proc") -> int | None:
    """Horário de início do processo (em ticks desde o boot), ou ``None``."""
    info = read_proc(pid, proc_root)
    return info.start_time if info is not None else None


def _numeric_entries(proc_root: str) -> list[int]:
    try:
        names = os.listdir(proc_root)
    except OSError:
        return []
    result = []
    for name in names:
        if name.isdigit():
            result.append(int(name))
    return result


def snapshot_procs(proc_root: str = "/proc") -> dict[int, ProcInfo]:
    """Fotografia de todos os processos visíveis em ``proc_root``."""
    snapshot: dict[int, ProcInfo] = {}
    for pid in _numeric_entries(proc_root):
        info = read_proc(pid, proc_root)
        if info is not None:
            snapshot[pid] = info
    return snapshot


def tagged_pids(
    tokens: Iterable[str],
    proc_root: str = "/proc",
    snapshot: Mapping[int, ProcInfo] | None = None,
) -> set[int]:
    """PIDs cujo ambiente contém ``TERMSWARM_SESSION_ID`` com um dos tokens."""
    wanted = {token for token in tokens if token}
    if not wanted:
        return set()
    prefix = SESSION_ENV_VAR.encode() + b"="
    me = os.getpid()
    candidates = (
        snapshot.keys() if snapshot is not None else _numeric_entries(proc_root)
    )
    result: set[int] = set()
    for pid in candidates:
        if pid == me:
            continue
        try:
            with open(f"{proc_root}/{pid}/environ", "rb") as handle:
                environ = handle.read()
        except OSError:
            # Processo encerrado ou de outro usuário: não é nosso.
            continue
        for entry in environ.split(b"\0"):
            if entry.startswith(prefix):
                try:
                    value = entry[len(prefix) :].decode("utf-8", "surrogateescape")
                except Exception:  # pragma: no cover - decodificação defensiva
                    break
                if value in wanted:
                    result.add(pid)
                break
    return result


def collect_session_processes(
    tokens: Iterable[str],
    roots: Mapping[int, int],
    proc_root: str = "/proc",
    self_pid: int | None = None,
) -> dict[int, int]:
    """Mapeia ``{pid: start_time}`` de todos os processos vivos das sessões.

    ``roots`` associa o PID de cada shell ao seu horário de início.  Um shell
    só é considerado vivo se PID e horário de início conferirem, o que evita
    confundir um PID reutilizado com a sessão original.
    """
    snapshot = snapshot_procs(proc_root)
    me = os.getpid() if self_pid is None else self_pid
    alive_roots = {
        pid
        for pid, start in roots.items()
        if pid in snapshot
        and snapshot[pid].start_time == start
        and snapshot[pid].state != "Z"
    }

    found: set[int] = set(alive_roots)

    children: dict[int, list[int]] = {}
    for info in snapshot.values():
        children.setdefault(info.ppid, []).append(info.pid)
    stack = list(alive_roots)
    while stack:
        current = stack.pop()
        for child in children.get(current, ()):
            if child not in found:
                found.add(child)
                stack.append(child)

    if alive_roots:
        for info in snapshot.values():
            if info.session in alive_roots or info.pgrp in alive_roots:
                found.add(info.pid)

    found.update(tagged_pids(tokens, proc_root=proc_root, snapshot=snapshot))

    targets: dict[int, int] = {}
    for pid in found:
        if pid <= 1 or pid == me:
            continue
        info = snapshot.get(pid)
        if info is None or info.state == "Z":
            continue
        targets[pid] = info.start_time
    return targets


def signal_process(
    pid: int,
    sig: int,
    expected_start: int | None = None,
    proc_root: str = "/proc",
) -> bool:
    """Envia um sinal conferindo antes se o PID ainda é o mesmo processo."""
    if pid <= 1 or pid == os.getpid():
        return False
    if expected_start is not None:
        info = read_proc(pid, proc_root)
        if info is None or info.state == "Z" or info.start_time != expected_start:
            return False
    try:
        os.kill(pid, sig)
        return True
    except (ProcessLookupError, PermissionError, OSError):
        return False


class Terminator:
    """Encerramento assíncrono de um conjunto de sessões.

    O primeiro passo ocorre em ``GLib.idle_add`` e a conclusão é informada por
    ``callback(TerminationResult)``.  O laço principal precisa estar ativo.
    """

    def __init__(
        self,
        manager: "ProcessManager",
        tokens: Sequence[str],
        roots: Mapping[int, int],
        callback: Callable[[TerminationResult], None] | None = None,
    ) -> None:
        self._manager = manager
        self._tokens = tuple(tokens)
        self._roots = dict(roots)
        self._callback = callback
        self._proc_root = manager.proc_root
        self._grace_ms = manager.grace_ms
        self._kill_wait_ms = manager.kill_wait_ms
        self._poll_ms = manager.poll_ms

        self._started_at = 0.0
        self._kill_started_at = 0.0
        self._phase = "term"
        self._forced = False
        self._finished = False
        self._source_id: int | None = None
        self._term_signaled: set[tuple[int, int]] = set()
        self._hup_signaled: set[tuple[int, int]] = set()
        self._kill_signaled: set[tuple[int, int]] = set()
        self.result: TerminationResult | None = None
        self._source_id = GLib.idle_add(self._begin)

    @property
    def finished(self) -> bool:
        return self._finished

    def _begin(self) -> bool:
        self._source_id = None
        self._started_at = time.monotonic()
        if self._tick():
            self._source_id = GLib.timeout_add(self._poll_ms, self._on_timeout)
        return False

    def _on_timeout(self) -> bool:
        if self._tick():
            return True
        self._source_id = None
        return False

    def _targets(self) -> dict[int, int]:
        return collect_session_processes(
            self._tokens, self._roots, proc_root=self._proc_root
        )

    def _tick(self) -> bool:
        now = time.monotonic()
        elapsed_ms = (now - self._started_at) * 1000.0
        targets = self._targets()

        if self._phase == "term":
            root_alive = [pid for pid in self._roots if pid in targets]
            non_roots = {pid: st for pid, st in targets.items() if pid not in self._roots}

            for pid, start in targets.items():
                key = (pid, start)
                if key not in self._term_signaled:
                    if signal_process(pid, signal.SIGTERM, start, self._proc_root):
                        self._term_signaled.add(key)

            # Só pede ao shell principal (SIGHUP) que saia quando não houver
            # mais nenhum outro processo da sessão: assim um agente em primeiro
            # plano recebe SIGTERM e tem a chance de encerrar com calma.
            if root_alive and not non_roots:
                for pid in root_alive:
                    start = self._roots[pid]
                    key = (pid, start)
                    if key not in self._hup_signaled:
                        if signal_process(pid, signal.SIGHUP, start, self._proc_root):
                            self._hup_signaled.add(key)

            if not targets:
                return self._finish(forced=False)
            if elapsed_ms >= self._grace_ms:
                self._phase = "kill"
                self._kill_started_at = now
                self._forced = True

        if self._phase == "kill":
            for pid, start in targets.items():
                key = (pid, start)
                if key not in self._kill_signaled:
                    if signal_process(pid, signal.SIGKILL, start, self._proc_root):
                        self._kill_signaled.add(key)
            if not targets:
                return self._finish(forced=self._forced)
            if (now - self._kill_started_at) * 1000.0 >= self._kill_wait_ms:
                return self._finish(forced=True, remaining=tuple(sorted(targets)))

        return True

    def _finish(self, forced: bool, remaining: tuple[int, ...] = ()) -> bool:
        if self._finished:
            return False
        self._finished = True
        self.result = TerminationResult(
            forced=forced,
            remaining=remaining,
            duration_ms=int((time.monotonic() - self._started_at) * 1000.0),
        )
        if remaining:
            log.warning(
                "Processos resistiram ao SIGKILL e permanecem vivos: %s", remaining
            )
        if self._callback is not None:
            try:
                self._callback(self.result)
            except Exception:  # pragma: no cover - proteção do laço principal
                log.exception("Erro no callback de encerramento")
        return False


class ProcessManager:
    """Fábrica de encerramentos assíncronos com tempos configuráveis."""

    def __init__(
        self,
        grace_ms: int = DEFAULT_GRACE_MS,
        kill_wait_ms: int = DEFAULT_KILL_WAIT_MS,
        poll_ms: int = DEFAULT_POLL_MS,
        proc_root: str = "/proc",
    ) -> None:
        self.grace_ms = max(0, int(grace_ms))
        self.kill_wait_ms = max(0, int(kill_wait_ms))
        self.poll_ms = max(1, int(poll_ms))
        self.proc_root = proc_root

    def collect(
        self, tokens: Sequence[str], roots: Mapping[int, int]
    ) -> dict[int, int]:
        """Processos vivos pertencentes às sessões informadas."""
        return collect_session_processes(tokens, roots, proc_root=self.proc_root)

    def terminate(
        self,
        tokens: Sequence[str],
        roots: Mapping[int, int],
        callback: Callable[[TerminationResult], None] | None = None,
    ) -> Terminator:
        """Inicia o encerramento assíncrono e retorna o manipulador."""
        return Terminator(self, tokens, roots, callback)
