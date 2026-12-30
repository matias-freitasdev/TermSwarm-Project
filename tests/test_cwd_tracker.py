"""Testes do interpretador de OSC 7 e da formatação do diretório."""

from __future__ import annotations

import pytest

from terminal.cwd_tracker import format_cwd, parse_osc7_uri


@pytest.mark.parametrize(
    "uri, expected",
    [
        ("file://host/tmp", "/tmp"),
        ("file:///home/matias", "/home/matias"),
        ("file://maquina/home/user/projetos/app", "/home/user/projetos/app"),
        ("file://host/caminho/com%20espaco", "/caminho/com espaco"),
        ("file://host/home/user/%C3%A1rea%20de%20trabalho", "/home/user/área de trabalho"),
        ("file://host/home/user/Meus Documentos", "/home/user/Meus Documentos"),
        ("file://host/", "/"),
        ("file://host/home/user/%23teste%3F", "/home/user/#teste?"),
        ("file://host/caminho%2Fcom%2525", "/caminho/com%25"),
    ],
)
def test_parse_osc7_uri_accepts_valid_uris(uri, expected):
    assert parse_osc7_uri(uri) == expected


@pytest.mark.parametrize(
    "uri",
    [
        None,
        "",
        "http://host/tmp",
        "file://",
        "file://host",
        "file://hostrelativo",
        "/tmp/apenas/caminho",
        "file://host/caminho\x00oculto",
        123,
    ],
)
def test_parse_osc7_uri_rejects_invalid_values(uri):
    assert parse_osc7_uri(uri) is None


@pytest.mark.parametrize(
    "path, home, expected",
    [
        ("/home/matias", "/home/matias", "~"),
        ("/home/matias/", "/home/matias", "~"),
        ("/home/matias/Projetos", "/home/matias", "~/Projetos"),
        ("/home/matias/Projetos/bip-chat", "/home/matias", "~/Projetos/bip-chat"),
        ("/home/matias2/Projetos", "/home/matias", "/home/matias2/Projetos"),
        ("/tmp", "/home/matias", "/tmp"),
        ("/home/matias/Meus Documentos", "/home/matias", "~/Meus Documentos"),
        ("/home/matias", "/home/matias/", "~"),
    ],
)
def test_format_cwd_abbreviates_only_the_real_home(path, home, expected):
    assert format_cwd(path, home) == expected


def test_format_cwd_edge_cases():
    assert format_cwd(None, "/home/matias") == "~"
    assert format_cwd("", "/home/matias") == "~"
    assert format_cwd("/tmp", None) == "/tmp"
    assert format_cwd("/tmp", "") == "/tmp"
    assert format_cwd("/", "/") == "~"
    assert format_cwd("/etc", "/") == "/etc"
    assert format_cwd("/qualquer", "/") == "/qualquer"
