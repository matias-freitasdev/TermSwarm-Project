"""Coleta assíncrona de quota real via mecanismos oficiais dos CLIs.

- Codex: ``codex app-server --listen stdio://`` com JSON-RPC oficial
  (``initialize`` → ``initialized`` → ``account/rateLimits/read``).  O CLI
  cuida da autenticação; o TermSwarm nunca lê tokens/credenciais.
- Gemini: não há API pública/oficial de quota para ferramentas externas; o
  estado fica indisponível com explicação (sem simular números).
"""

from __future__ import annotations

import json
import logging
import os
import selectors
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from agents.quota import parse_codex_rate_limits
from version import __version__

log = logging.getLogger(__name__)

DEFAULT_CODEX_TIMEOUT_S = 10.0


@dataclass(frozen=True)
class CodexFetchResult:
    """Resultado de uma consulta ao Codex app-server."""

    windows: tuple = ()
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and bool(self.windows)


class _CodexFetchError(Exception):
    pass


class _CodexCancelled(Exception):
    pass


def _terminate_process_group(proc: subprocess.Popen) -> None:
    """Encerra o app-server e eventuais filhos, sem bloquear por muito tempo."""
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.terminate()
            except OSError:
                pass
    try:
        proc.wait(timeout=0.6)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=0.5)
        except subprocess.TimeoutExpired:
            pass
    for stream in (proc.stdin, proc.stdout):
        try:
            if stream is not None:
                stream.close()
        except OSError:
            pass


def _send_json(proc: subprocess.Popen, payload: dict[str, Any]) -> None:
    if proc.stdin is None:
        raise _CodexFetchError("stdin do app-server indisponível")
    try:
        proc.stdin.write((json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8"))
        proc.stdin.flush()
    except (BrokenPipeError, OSError) as exc:
        raise _CodexFetchError("app-server encerrou antes de receber a consulta") from exc


def _read_response(
    proc: subprocess.Popen,
    request_id: int,
    *,
    deadline: float,
    cancel_event: threading.Event | None,
) -> dict[str, Any]:
    if proc.stdout is None:
        raise _CodexFetchError("stdout do app-server indisponível")
    selector = selectors.DefaultSelector()
    try:
        selector.register(proc.stdout, selectors.EVENT_READ)
        buffer = b""
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise _CodexCancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _CodexFetchError("tempo esgotado ao consultar o Codex")
            events = selector.select(min(remaining, 0.1))
            if not events:
                continue
            try:
                chunk = os.read(proc.stdout.fileno(), 4096)
            except OSError as exc:
                raise _CodexFetchError("falha ao ler resposta do app-server") from exc
            if not chunk:
                raise _CodexFetchError("app-server encerrou antes de responder")
            buffer += chunk
            if len(buffer) > 4_000_000:
                raise _CodexFetchError("resposta grande demais do app-server")
            while b"\n" in buffer:
                raw_line, buffer = buffer.split(b"\n", 1)
                raw_line = raw_line.strip()
                if not raw_line:
                    continue
                try:
                    message = json.loads(raw_line.decode("utf-8", "replace"))
                except (ValueError, TypeError):
                    continue
                if not isinstance(message, dict):
                    continue
                if message.get("id") != request_id:
                    # Notificações e respostas de outras requisições são ignoradas.
                    continue
                if "error" in message and message.get("error") is not None:
                    raise _CodexFetchError("o app-server retornou erro")
                if "result" in message:
                    return message
    finally:
        selector.close()


def fetch_codex_rate_limits(
    executable: str,
    *,
    timeout: float = DEFAULT_CODEX_TIMEOUT_S,
    cancel_event: threading.Event | None = None,
    on_process: Callable[[subprocess.Popen | None], None] | None = None,
) -> CodexFetchResult:
    """Consulta a quota do Codex usando o app-server oficial via stdio.

    Mantém o stdin aberto até receber a resposta (o app-server encerra se vir
    EOF antes de responder) e encerra o grupo de processos ao final.
    """
    proc: subprocess.Popen | None = None
    try:
        try:
            proc = subprocess.Popen(
                [executable, "app-server", "--listen", "stdio://"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
                start_new_session=True,
            )
        except OSError:
            return CodexFetchResult(error="não foi possível iniciar o Codex app-server")
        if on_process is not None:
            try:
                on_process(proc)
            except Exception:
                pass
        deadline = time.monotonic() + max(0.1, float(timeout))
        try:
            _send_json(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "clientInfo": {
                            "name": "termswarm",
                            "title": "TermSwarm",
                            "version": __version__,
                        }
                    },
                },
            )
            _read_response(
                proc, 1, deadline=deadline, cancel_event=cancel_event
            )
            _send_json(proc, {"jsonrpc": "2.0", "method": "initialized", "params": {}})
            _send_json(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "account/rateLimits/read",
                    "params": {"excludeResetCreditDetails": True},
                },
            )
            response = _read_response(
                proc, 2, deadline=deadline, cancel_event=cancel_event
            )
        except _CodexCancelled:
            return CodexFetchResult(error="consulta cancelada")
        except _CodexFetchError as exc:
            return CodexFetchResult(error=str(exc) or "falha ao consultar o Codex")
        except Exception:
            log.debug("Erro inesperado ao consultar Codex app-server", exc_info=True)
            return CodexFetchResult(error="erro inesperado ao consultar o Codex")

        result = response.get("result")
        windows = parse_codex_rate_limits(result)
        if not windows:
            return CodexFetchResult(
                error=(
                    "o Codex não retornou janelas de quota para esta conta "
                    "(verifique login e assinatura ChatGPT)"
                )
            )
        return CodexFetchResult(windows=windows)
    finally:
        if proc is not None:
            _terminate_process_group(proc)
            if on_process is not None:
                try:
                    on_process(None)
                except Exception:
                    pass
