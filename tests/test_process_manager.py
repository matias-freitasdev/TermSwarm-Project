"""Testes do gerenciamento de processos com processos reais do sistema.

Os testes iniciam um "shell" líder de sessão (como o VTE faz), com:
* filhos que obedecem ao SIGTERM;
* um filho que ignora SIGTERM (exige SIGKILL após a carência);
* um daemon que criou nova sessão (setsid) mas herdou a tag de ambiente;
* um neto (descendente de segundo nível);
* um daemon com outra tag (não pode ser tocado);
* um processo sem relação alguma (não pode ser tocado).
"""

from __future__ import annotations

import os
import select
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

import pytest
from gi.repository import GLib

from terminal import process_manager as pm
from terminal.process_manager import (
    ProcInfo,
    ProcessManager,
    TerminationResult,
    collect_session_processes,
    process_start_time,
    read_proc,
    signal_process,
    snapshot_procs,
    tagged_pids,
)

CHILDREN_HELPER = r'''
def _children_of(pid):
    import os
    result = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            data = open("/proc/" + name + "/stat", "rb").read()
            right = data.rfind(b")")
            fields = data[right + 2:].split()
            if int(fields[1]) == pid:
                result.append(int(name))
        except (OSError, ValueError, IndexError):
            pass
    return result
'''

# Sessão completa (ver docstring do módulo).
FULL_SCRIPT = (
    r'''
import os, signal, subprocess, sys, time
tag = sys.argv[1]
base = dict(os.environ)
env = dict(base)
env["TERMSWARM_SESSION_ID"] = tag

def ignore_term():
    signal.signal(signal.SIGTERM, signal.SIG_IGN)

obedient = subprocess.Popen(["sleep", "300"], env=env)
stubborn = subprocess.Popen(["sleep", "300"], env=env, preexec_fn=ignore_term)
# Daemon "órfão": um intermediário cria nova sessão, dispara o sleep com a tag
# no ambiente e sai; o sleep fica adotado pelo init, fora da árvore e da sessão.
escape_code = (
    "import os, subprocess; "
    "p = subprocess.Popen(['sleep', '300'], env=dict(os.environ)); "
    "print(p.pid, flush=True); os._exit(0)"
)
esc = subprocess.Popen(
    [sys.executable, "-c", escape_code],
    env=env,
    start_new_session=True,
    stdout=subprocess.PIPE,
    text=True,
)
daemon = int(esc.stdout.readline().strip())
esc.wait()
mid = subprocess.Popen(["bash", "-c", "sleep 300 & wait"], env=env)
'''
    + CHILDREN_HELPER
    + r'''
deadline = time.time() + 5
while time.time() < deadline:
    kids = _children_of(mid.pid)
    if kids:
        break
    time.sleep(0.02)
grandchild = kids[0]
print(" ".join(str(p) for p in (
    obedient.pid, stubborn.pid, daemon, mid.pid, grandchild
)), flush=True)
time.sleep(300)
'''
)

# Sessão simples: líder e dois filhos que obedecem ao SIGTERM.
SIMPLE_SCRIPT = r'''
import subprocess, sys, time
env = dict(__import__("os").environ)
env["TERMSWARM_SESSION_ID"] = sys.argv[1]
a = subprocess.Popen(["sleep", "300"], env=env)
b = subprocess.Popen(["sleep", "300"], env=env)
print(f"{a.pid} {b.pid}", flush=True)
time.sleep(300)
'''

# Sessão com um único filho que ignora SIGTERM (o líder também ignora).
STUBBORN_SCRIPT = r'''
import signal, subprocess, sys, time
def ignore_term():
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
env = dict(__import__("os").environ)
env["TERMSWARM_SESSION_ID"] = sys.argv[1]
stubborn = subprocess.Popen(["sleep", "300"], env=env, preexec_fn=ignore_term)
print(stubborn.pid, flush=True)
signal.signal(signal.SIGTERM, signal.SIG_IGN)
time.sleep(300)
'''


def is_running(pid: int) -> bool:
    info = read_proc(pid)
    return info is not None and info.state != "Z"


def wait_not_running(pids, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if all(not is_running(pid) for pid in pids):
            return True
        time.sleep(0.03)
    return all(not is_running(pid) for pid in pids)


def force_kill(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


@dataclass
class SessionHandle:
    leader: subprocess.Popen
    token: str
    start_time: int
    stderr_file: object
    pids: list[int] = field(default_factory=list)
    extras: list[int] = field(default_factory=list)

    def cleanup(self) -> None:
        """Mata tudo o que pertence à sessão, mesmo após uma falha no teste."""
        targets = set(self.pids) | set(self.extras)
        if self.start_time:
            targets |= set(
                collect_session_processes([self.token], {self.leader.pid: self.start_time})
            )
        try:
            os.killpg(self.leader.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
        for pid in targets:
            if pid and is_running(pid):
                force_kill(pid)
        try:
            if self.leader.poll() is None:
                self.leader.kill()
            self.leader.wait(timeout=3)
        except Exception:
            pass
        # Garante que nenhum processo da sessão sobreviva (inclusive os que
        # escaparam para outra sessão com a tag de ambiente).
        for pid in targets:
            if pid and is_running(pid):
                force_kill(pid)
        try:
            self.leader.stdout.close()
        except Exception:
            pass
        try:
            self.stderr_file.close()
        except Exception:
            pass


@contextmanager
def running_session(script: str, token: str):
    env = dict(os.environ)
    env["TERMSWARM_SESSION_ID"] = token
    stderr_file = tempfile.TemporaryFile(mode="w+", encoding="utf-8")
    leader = subprocess.Popen(
        [sys.executable, "-c", script, token],
        stdout=subprocess.PIPE,
        stderr=stderr_file,
        text=True,
        bufsize=1,
        env=env,
        start_new_session=True,
    )
    start = process_start_time(leader.pid) or 0
    handle = SessionHandle(
        leader=leader, token=token, start_time=start, stderr_file=stderr_file
    )
    try:
        ready, _, _ = select.select([leader.stdout], [], [], 10.0)
        if not ready:
            stderr_file.seek(0)
            raise AssertionError("o script líder não reportou os PIDs: " + stderr_file.read())
        line = leader.stdout.readline().strip()
        if not line:
            stderr_file.seek(0)
            raise AssertionError("script líder falhou: " + stderr_file.read())
        handle.pids = [int(part) for part in line.split()]
        yield handle
    finally:
        handle.cleanup()


def start_unrelated(tag: str | None = None) -> subprocess.Popen:
    env = dict(os.environ)
    if tag is not None:
        env["TERMSWARM_SESSION_ID"] = tag
    else:
        env.pop("TERMSWARM_SESSION_ID", None)
    return subprocess.Popen(
        ["sleep", "300"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
        start_new_session=True,
    )


def stop_process(proc: subprocess.Popen) -> None:
    try:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=3)
    except Exception:
        pass


def run_termination(
    manager: ProcessManager,
    tokens,
    roots,
    timeout: float = 15.0,
) -> TerminationResult:
    loop = GLib.MainLoop()
    outcome: dict = {}

    def on_done(result: TerminationResult) -> None:
        outcome["result"] = result
        loop.quit()

    def on_timeout() -> bool:
        outcome["timeout"] = True
        loop.quit()
        return False

    safety = GLib.timeout_add(int(timeout * 1000), on_timeout)
    manager.terminate(list(tokens), dict(roots), on_done)
    loop.run()
    if not outcome.get("timeout"):
        try:
            GLib.source_remove(safety)
        except Exception:
            pass
    assert "result" in outcome, "o encerramento não terminou dentro do tempo limite"
    return outcome["result"]


# ------------------------------------------------------------ /proc sintético
def _fake_stat(pid, comm, state, ppid, pgrp, session, start):
    return (
        f"{pid} ({comm}) {state} {ppid} {pgrp} {session} 0 -1 0 0 0 0 0 0 0 0 0 "
        f"20 0 1 0 {start}\n"
    )


def test_read_proc_parses_names_with_spaces_and_parentheses(tmp_path):
    proc = tmp_path / "proc"
    (proc / "4242").mkdir(parents=True)
    (proc / "4242" / "stat").write_text(
        _fake_stat(4242, "my (weird) proc", "S", 1, 4242, 4242, 987654),
        encoding="utf-8",
    )
    info = read_proc(4242, proc_root=str(proc))
    assert info == ProcInfo(
        pid=4242,
        comm="my (weird) proc",
        state="S",
        ppid=1,
        pgrp=4242,
        session=4242,
        start_time=987654,
    )
    assert process_start_time(4242, proc_root=str(proc)) == 987654
    assert read_proc(9999, proc_root=str(proc)) is None


def test_read_proc_tolerates_malformed_files(tmp_path):
    proc = tmp_path / "proc"
    (proc / "1").mkdir(parents=True)
    (proc / "1" / "stat").write_text("sem parenteses", encoding="utf-8")
    (proc / "2").mkdir()
    (proc / "2" / "stat").write_text("2 (curto) S 1 2 3\n", encoding="utf-8")
    (proc / "3").mkdir()
    (proc / "3" / "stat").write_text(
        "3 (ruim) S x y z 0 -1 0 0 0 0 0 0 0 0 20 0 1 0 5\n", encoding="utf-8"
    )
    for pid in (1, 2, 3, 4):
        assert read_proc(pid, proc_root=str(proc)) is None
    assert read_proc(1, proc_root=str(tmp_path / "inexistente")) is None


def test_snapshot_and_tagged_pids_on_fake_proc(tmp_path):
    proc = tmp_path / "proc"
    for pid, tag in ((101, "token-a"), (102, "token-b"), (103, None)):
        (proc / str(pid)).mkdir(parents=True)
        (proc / str(pid) / "stat").write_text(
            _fake_stat(pid, "proc", "S", 1, pid, pid, 10 + pid), encoding="utf-8"
        )
        environ = b"PATH=/usr/bin\0HOME=/tmp\0"
        if tag:
            environ += b"TERMSWARM_SESSION_ID=" + tag.encode() + b"\0"
        (proc / str(pid) / "environ").write_bytes(environ)
    (proc / "uptime").write_text("123", encoding="utf-8")
    (proc / "abc").mkdir()

    snapshot = snapshot_procs(str(proc))
    assert set(snapshot) == {101, 102, 103}
    assert snapshot[103].start_time == 113
    assert tagged_pids(["token-a"], proc_root=str(proc)) == {101}
    assert tagged_pids(["token-a", "token-b"], proc_root=str(proc)) == {101, 102}
    assert tagged_pids([], proc_root=str(proc)) == set()
    assert tagged_pids(["inexistente"], proc_root=str(proc)) == set()

    # Coleta: o pid 102 tem outra tag e não é descendente do líder 101.
    found = collect_session_processes(
        ["token-a"], {101: 111}, proc_root=str(proc), self_pid=os.getpid()
    )
    assert set(found) == {101}
    # Sem a tag correta, 102 continua fora; 103 é filho de 101 (ppid=1? não):
    # 101 está sozinho na própria sessão, então apenas ele é coletado.
    found = collect_session_processes([], {101: 111}, proc_root=str(proc), self_pid=os.getpid())
    assert set(found) == {101}


def test_collect_uses_start_time_to_avoid_pid_reuse(tmp_path):
    proc = tmp_path / "proc"
    (proc / "500").mkdir(parents=True)
    (proc / "500" / "stat").write_text(
        _fake_stat(500, "proc", "S", 1, 500, 500, 777), encoding="utf-8"
    )
    (proc / "500" / "environ").write_bytes(b"PATH=/bin\0")
    assert collect_session_processes([], {500: 777}, str(proc)) == {500: 777}
    assert collect_session_processes([], {500: 778}, str(proc)) == {}
    # Zumbis são ignorados.
    (proc / "500" / "stat").write_text(
        _fake_stat(500, "proc", "Z", 1, 500, 500, 777), encoding="utf-8"
    )
    assert collect_session_processes([], {500: 777}, str(proc)) == {}


# ---------------------------------------------------------------- segurança
def test_signal_process_safety_guards():
    assert signal_process(1, signal.SIGTERM) is False
    assert signal_process(0, signal.SIGTERM) is False
    assert signal_process(-1, signal.SIGTERM) is False
    assert signal_process(os.getpid(), signal.SIGKILL) is False
    assert signal_process(2**22 + 12345, 0) is False

    victim = start_unrelated()
    try:
        start = process_start_time(victim.pid)
        assert start is not None
        assert signal_process(victim.pid, 0, expected_start=start + 1) is False
        assert signal_process(victim.pid, 0, expected_start=start) is True
        assert is_running(victim.pid)
        assert signal_process(victim.pid, signal.SIGTERM, expected_start=start) is True
        assert victim.wait(timeout=3) == -signal.SIGTERM
    finally:
        stop_process(victim)


# ----------------------------------------------------- encerramento completo
def test_full_session_is_collected_and_terminated():
    token = "sessao-a"
    manager = ProcessManager(grace_ms=500, kill_wait_ms=800, poll_ms=20)
    unrelated = start_unrelated()
    other = start_unrelated("outra-sessao")
    try:
        with running_session(FULL_SCRIPT, token) as sess:
            leader = sess.leader.pid
            obedient, stubborn, daemon, mid, grandchild = sess.pids
            start = process_start_time(leader)
            assert start is not None

            expected = {leader, obedient, stubborn, daemon, mid, grandchild}
            snapshot = snapshot_procs()
            # Confere que o neto é mesmo descendente do filho intermediário.
            assert snapshot[grandchild].ppid == mid
            # O daemon está órfão: fora da árvore e de outra sessão; só a tag
            # de ambiente ainda o liga à sessão original.
            assert snapshot[daemon].ppid != leader
            assert snapshot[daemon].session != leader

            collected = collect_session_processes([token], {leader: start})
            assert set(collected) == expected
            assert unrelated.pid not in collected
            assert other.pid not in collected  # tag diferente e sem parentesco

            # A tag de ambiente é o que alcança o daemon que escapou da sessão.
            sem_tag = collect_session_processes([], {leader: start})
            assert daemon not in sem_tag
            assert other.pid not in sem_tag
            assert {leader, obedient, stubborn, mid, grandchild} <= set(sem_tag)
            with_wrong_token = collect_session_processes(["outra-sessao"], {leader: start})
            assert daemon not in with_wrong_token

            result = run_termination(manager, [token], {leader: start})
            assert result.forced is True
            assert result.remaining == ()
            assert result.duration_ms >= 450
            assert result.duration_ms < 8000
            assert wait_not_running(expected), "processos da sessão continuaram vivos"
            # Nada fora da sessão foi encerrado.
            assert is_running(unrelated.pid)
            assert is_running(other.pid)
            assert collect_session_processes([token], {leader: start}) == {}
            # O processo "other" pertence a outra tag e continua coletável nela.
            assert other.pid in tagged_pids(["outra-sessao"])
    finally:
        stop_process(unrelated)
        stop_process(other)


def test_well_behaved_session_ends_before_grace_period():
    token = "sessao-calma"
    manager = ProcessManager(grace_ms=3000, kill_wait_ms=500, poll_ms=20)
    with running_session(SIMPLE_SCRIPT, token) as sess:
        leader = sess.leader.pid
        a, b = sess.pids
        start = process_start_time(leader)
        assert set(collect_session_processes([token], {leader: start})) == {leader, a, b}
        result = run_termination(manager, [token], {leader: start}, timeout=10.0)
        assert result.forced is False
        assert result.remaining == ()
        assert result.duration_ms < 2000  # não esperou a carência de 3 s
        assert wait_not_running([leader, a, b])


def test_term_ignoring_session_is_forced_after_grace():
    token = "sessao-teimosa"
    grace_ms = 400
    manager = ProcessManager(grace_ms=grace_ms, kill_wait_ms=800, poll_ms=20)
    with running_session(STUBBORN_SCRIPT, token) as sess:
        (stubborn,) = sess.pids
        leader = sess.leader.pid
        start = process_start_time(leader)
        collected = collect_session_processes([token], {leader: start})
        assert set(collected) == {leader, stubborn}

        result = run_termination(manager, [token], {leader: start})
        assert result.forced is True
        assert result.remaining == ()
        assert result.duration_ms >= grace_ms - 50
        assert wait_not_running([leader, stubborn])


def test_wrong_start_time_never_kills_unrelated_process():
    unrelated = start_unrelated()
    try:
        start = process_start_time(unrelated.pid)
        assert collect_session_processes(["x"], {unrelated.pid: start + 7}) == {}
        manager = ProcessManager(grace_ms=100, kill_wait_ms=200, poll_ms=10)
        result = run_termination(manager, ["x"], {unrelated.pid: start + 7}, timeout=6.0)
        assert result.forced is False
        assert result.remaining == ()
        assert is_running(unrelated.pid)
    finally:
        stop_process(unrelated)


def test_nonexistent_processes_finish_immediately():
    manager = ProcessManager(grace_ms=500, kill_wait_ms=500, poll_ms=10)
    result = run_termination(manager, ["token-vazio"], {2**22 + 54321: 1}, timeout=6.0)
    assert result.forced is False
    assert result.remaining == ()
    assert result.duration_ms < 400
