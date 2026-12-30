"""Interpretação do diretório atual reportado pelo shell (OSC 7).

O shell integrado emite ``ESC ] 7 ; file://<host>/<caminho> BEL`` a cada
prompt.  O VTE repassa essa URI sem decodificá-la; aqui ela é convertida em
um caminho local e formatada para exibição (com ``~`` no lugar da home).
"""

from __future__ import annotations

from urllib.parse import unquote

_FILE_PREFIX = "file://"


def parse_osc7_uri(uri: str | None) -> str | None:
    """Converte uma URI OSC 7 em caminho local.

    Aceita ``file://host/caminho`` e ``file:///caminho``, com caracteres
    percent-encoded ou não.  Retorna ``None`` para entradas que não sejam
    URIs ``file://`` com um caminho absoluto.
    """
    if not uri or not isinstance(uri, str):
        return None
    if not uri.startswith(_FILE_PREFIX):
        return None
    rest = uri[len(_FILE_PREFIX) :]
    slash = rest.find("/")
    if slash < 0:
        return None
    path = unquote(rest[slash:])
    if not path.startswith("/"):
        return None
    # Caminhos de diretório não podem conter NUL; qualquer outra coisa é
    # responsabilidade de quem exibe (a interface escapa o texto).
    if "\x00" in path:
        return None
    return path


def format_cwd(path: str | None, home: str | None) -> str:
    """Formata o diretório para a barra lateral, abreviando a home como ``~``."""
    if not path:
        return "~"
    if not home or home == "/":
        return "~" if path == "/" else path
    home = home.rstrip("/") or "/"
    if path == home:
        return "~"
    prefix = home + "/"
    if path.startswith(prefix):
        rest = path[len(home) :].rstrip("/")
        return "~" + rest if rest else "~"
    return path
