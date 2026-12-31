"""Descoberta robusta de executáveis de agentes de IA.

O TermSwarm pode ser iniciado de duas formas com ambientes bem diferentes:

* a partir de um terminal (``./app.py``), onde o shell interativo carrega
  ``~/.bashrc`` e inicializadores como o nvm, colocando diretórios de
  versões do Node no ``PATH``;
* pelo atalho gráfico (arquivo ``.desktop``), em que o ``PATH`` vem da
  sessão gráfica e normalmente contém apenas diretórios padrão como
  ``~/.local/bin`` e ``/usr/bin`` — o nvm, por ser inicializado no
  ``~/.bashrc`` de shells interativos, não está presente.

Como Gemini CLI e OpenCode costumam ser instalados via ``npm -g`` dentro de
uma versão do Node gerenciada pelo nvm (ou por volta/asdf/mise/pnpm/bun),
a simples consulta a ``shutil.which`` no ``PATH`` do processo deixa de
encontrá-los no lançamento gráfico, embora funcionem no terminal.

Este módulo centraliza uma estratégia única de descoberta, usada tanto por
:class:`agents.runtime.AgentRuntime` quanto por
:class:`agents.specs.AgentSpec`:

1. respeita integralmente o ``PATH`` do ambiente (precedência do usuário);
2. procura em diretórios comuns de instalação do usuário e do sistema;
3. procura em diretórios de gerenciadores de versão (nvm, fnm, volta, asdf,
   mise, pnpm, yarn e bun), incluindo **todas** as versões de Node
   instaladas no nvm — sem depender de uma versão específica;
4. valida o candidato: arquivo executável, symlink íntegro e interpretador
   de shebang disponível (evita falsos positivos de symlinks quebrados ou
   scripts Node órfãos).

Nenhum caminho específico de máquina é embutido: tudo é derivado de ``HOME``,
de variáveis de ambiente dos gerenciadores e de globs de diretórios padrão.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
from typing import Mapping, Sequence

# Diretórios binários comuns do usuário (relativos a HOME) e do sistema.
# A ordem reflete a precedência habitual: binários do usuário antes dos do
# sistema.  Diretórios de gerenciadores de versão são inseridos entre os
# dois grupos (veja :func:`candidate_bin_dirs`).
_USER_BIN_DIRS = (
    ".local/bin",
    "bin",
    ".bin",
    ".cargo/bin",
    ".opencode/bin",
)

_SYSTEM_BIN_DIRS = (
    "/usr/local/sbin",
    "/usr/local/bin",
    "/usr/sbin",
    "/usr/bin",
    "/sbin",
    "/bin",
    "/snap/bin",
)

# Tempo máximo do smoke test opcional de ``--version``.
VERSION_PROBE_TIMEOUT_S = 6.0


# --------------------------------------------------------------- utilidades
def _abspath(path: str) -> str:
    return os.path.abspath(os.path.expanduser(os.path.expandvars(path)))


def _existing_dirs(dirs: Sequence[str]) -> list[str]:
    """Filtra diretórios existentes, absolutos e sem duplicatas."""
    result: list[str] = []
    seen: set[str] = set()
    for raw in dirs:
        if not raw:
            continue
        path = _abspath(raw)
        if path in seen:
            continue
        seen.add(path)
        if os.path.isdir(path):
            result.append(path)
    return result


def _node_version_sort_key(path: str) -> tuple[int, ...]:
    """Extrai a versão do diretório ``.../versions/node/v22.14.0/bin``."""
    version_dir = os.path.basename(os.path.dirname(path))
    numbers = re.findall(r"\d+", version_dir)
    return tuple(int(n) for n in numbers) if numbers else (0,)


def _nvm_default_bin(nvm_dir: str) -> str | None:
    """Retorna o ``bin`` da versão default do nvm, se o alias for exato."""
    alias_file = os.path.join(nvm_dir, "alias", "default")
    try:
        with open(alias_file, "r", encoding="utf-8") as handle:
            alias = handle.read().strip()
    except OSError:
        return None
    # Aliases como "lts/*" ou "node" exigiriam resolver o nvm.sh; o glob de
    # todas as versões já cobre o caso.  Aqui aproveitamos apenas "v22.x.y".
    if not re.fullmatch(r"v?\d+(?:\.\d+)*", alias):
        return None
    candidate = os.path.join(nvm_dir, "versions", "node", alias, "bin")
    return candidate if os.path.isdir(candidate) else None


# ------------------------------------------------- gerenciadores de versão
def version_manager_bin_dirs(
    home: str, env: Mapping[str, str] | None = None
) -> list[str]:
    """Diretórios ``bin``/``shims`` de gerenciadores de versão presentes."""
    env = env or os.environ
    dirs: list[str] = []

    # --- nvm (Node Version Manager) -------------------------------------
    nvm_dir = env.get("NVM_DIR") or os.path.join(home, ".nvm")
    default_bin = _nvm_default_bin(nvm_dir)
    if default_bin:
        dirs.append(default_bin)
    nvm_bins = glob.glob(os.path.join(nvm_dir, "versions", "node", "*", "bin"))
    # Versão default primeiro; depois as demais, da mais nova para a mais antiga.
    nvm_bins.sort(key=_node_version_sort_key, reverse=True)
    if default_bin:
        nvm_bins = [d for d in nvm_bins if _abspath(d) != _abspath(default_bin)]
    dirs.extend(nvm_bins)

    # --- fnm (Fast Node Manager) ----------------------------------------
    multishell = env.get("FNM_MULTISHELL_PATH")
    if multishell:
        dirs.append(multishell)
    fnm_roots = [
        env.get("FNM_DIR"),
        os.path.join(home, ".local", "share", "fnm"),
        os.path.join(home, ".fnm"),
    ]
    for root in fnm_roots:
        if root:
            dirs.extend(
                glob.glob(os.path.join(root, "node-versions", "*", "installation", "bin"))
            )

    # --- Volta -----------------------------------------------------------
    volta_home = env.get("VOLTA_HOME") or os.path.join(home, ".volta")
    dirs.append(os.path.join(volta_home, "bin"))

    # --- asdf ------------------------------------------------------------
    asdf_data = env.get("ASDF_DATA_DIR") or os.path.join(home, ".asdf")
    dirs.append(os.path.join(asdf_data, "shims"))
    dirs.append(os.path.join(asdf_data, "bin"))

    # --- mise (antigo rtx) ----------------------------------------------
    mise_data = env.get("MISE_DATA_DIR") or os.path.join(
        home, ".local", "share", "mise"
    )
    dirs.append(os.path.join(mise_data, "shims"))
    dirs.append(os.path.join(home, ".mise", "shims"))
    # Instalações diretas do mise (quando não se usa shims).
    dirs.extend(glob.glob(os.path.join(mise_data, "installs", "node", "*", "bin")))

    # --- pnpm ------------------------------------------------------------
    pnpm_home = env.get("PNPM_HOME") or os.path.join(
        home, ".local", "share", "pnpm"
    )
    dirs.append(pnpm_home)

    # --- Yarn ------------------------------------------------------------
    dirs.append(os.path.join(home, ".yarn", "bin"))

    # --- Bun -------------------------------------------------------------
    bun_install = env.get("BUN_INSTALL") or os.path.join(home, ".bun")
    dirs.append(os.path.join(bun_install, "bin"))

    return _existing_dirs(dirs)


def candidate_bin_dirs(
    home: str | None = None, env: Mapping[str, str] | None = None
) -> list[str]:
    """Todos os diretórios extras pesquisados, em ordem de precedência."""
    env = env or os.environ
    home = home or env.get("HOME") or os.path.expanduser("~")

    user_dirs = [os.path.join(home, rel) for rel in _USER_BIN_DIRS]
    manager_dirs = version_manager_bin_dirs(home, env)
    system_dirs = list(_SYSTEM_BIN_DIRS)

    return _existing_dirs([*user_dirs, *manager_dirs, *system_dirs])


def augmented_path(
    env: Mapping[str, str] | None = None, home: str | None = None
) -> str:
    """Retorna um ``PATH`` com os diretórios extras anexados (sem duplicar).

    As entradas originais do ``PATH`` são preservadas integralmente e vêm
    primeiro; os diretórios descobertos são anexados apenas quando ainda
    não estão presentes.
    """
    env = env or os.environ
    home = home or env.get("HOME") or os.path.expanduser("~")
    original = env.get("PATH") or os.defpath
    entries = original.split(os.pathsep) if original else []

    known = {_abspath(e) for e in entries if e}
    for directory in candidate_bin_dirs(home, env):
        if directory not in known:
            entries.append(directory)
            known.add(directory)
    return os.pathsep.join(entries)


# ------------------------------------------------------------- validação
def _is_executable_file(path: str) -> bool:
    """Arquivo executável, seguindo symlinks (rejeita link quebrado/diretório)."""
    try:
        return os.path.isfile(path) and os.access(path, os.X_OK)
    except OSError:
        return False


def _resolve_interpreter(
    interpreter: str, script_path: str, search_dirs: Sequence[str]
) -> str | None:
    """Localiza o interpretador de um shebang (absoluto ou via ``env``)."""
    if os.path.isabs(interpreter) or os.sep in interpreter:
        return interpreter if _is_executable_file(interpreter) else None

    # ``#!/usr/bin/env node``: o env procura no PATH do processo.  Incluímos
    # o diretório do próprio script (caso de symlinks npm em um diretório
    # bin com o interpretador irmão, como o node do nvm) e os demais diretórios.
    script_dir = os.path.dirname(script_path)
    for directory in [script_dir, *search_dirs]:
        candidate = os.path.join(directory, interpreter)
        if _is_executable_file(candidate):
            return candidate
    found = shutil.which(interpreter, path=os.pathsep.join(search_dirs))
    return found if found and _is_executable_file(found) else None


def _shebang_is_runnable(path: str, search_dirs: Sequence[str]) -> bool:
    """Valida o interpretador do shebang; binários sem shebang são aceitos."""
    try:
        with open(path, "rb") as handle:
            first_line = handle.read(256).splitlines()[0]
    except (OSError, IndexError):
        return False

    if not first_line.startswith(b"#!"):
        # ELF ou outro binário sem shebang: a permissão de execução basta.
        return True

    line = first_line[2:].decode("utf-8", "replace").strip()
    tokens = line.split()
    if not tokens:
        return True

    if os.path.basename(tokens[0]) == "env":
        index = 1
        # Ignora opções do env como "-S" / "--split-string".
        while index < len(tokens) and tokens[index].startswith("-"):
            index += 1
        if index >= len(tokens):
            return True
        interpreter = tokens[index]
    else:
        interpreter = tokens[0]

    return _resolve_interpreter(interpreter, path, search_dirs) is not None


# --------------------------------------------------------------- consulta
def find_agent_executable(
    command: str,
    *,
    env: Mapping[str, str] | None = None,
    home: str | None = None,
) -> str | None:
    """Retorna o caminho absoluto de ``command`` ou ``None``.

    A busca respeita o ``PATH`` do ambiente e, em seguida, os diretórios
    comuns e de gerenciadores de versão.  O candidato precisa ser um
    arquivo executável com symlink íntegro e interpretador válido.
    """
    if not command:
        return None
    env = env if env is not None else os.environ
    home = home or env.get("HOME") or os.path.expanduser("~")

    path_entries = (env.get("PATH") or os.defpath).split(os.pathsep)
    extras = candidate_bin_dirs(home, env)

    search_dirs: list[str] = []
    seen: set[str] = set()
    for directory in [*path_entries, *extras]:
        if not directory:
            continue
        absolute = _abspath(directory)
        if absolute in seen:
            continue
        seen.add(absolute)
        search_dirs.append(absolute)

    for directory in search_dirs:
        candidate = os.path.join(directory, command)
        if not _is_executable_file(candidate):
            continue
        if not _shebang_is_runnable(candidate, search_dirs):
            # Symlink/script existe, mas o interpretador não: evita falso
            # positivo (ex.: versão do Node removida deixando script órfão).
            continue
        return os.path.abspath(candidate)

    return None


def probe_executable(
    path: str,
    *,
    args: Sequence[str] = ("--version",),
    timeout: float = VERSION_PROBE_TIMEOUT_S,
    env: Mapping[str, str] | None = None,
    home: str | None = None,
) -> tuple[bool, str]:
    """Smoke test opcional: executa ``path --version`` com timeout curto.

    Não é usado na listagem do menu (para não iniciar CLIs pesados a cada
    abertura); serve a testes e diagnóstico manual de "o executável realmente
    inicia".  O ambiente tem o ``PATH`` aumentado para que shebangs
    ``/usr/bin/env node`` funcionem mesmo em ambiente gráfico reduzido.
    """
    run_env = dict(os.environ if env is None else env)
    path_value = augmented_path(run_env, home)
    # O interpretador de um shebang ``/usr/bin/env node`` deve ser resolvido
    # primeiro no diretório do próprio executável (caso dos CLIs npm dentro do
    # bin do nvm, onde o node é irmão do CLI).  Isso reproduz a precedência que
    # o nvm dá ao prepender seu diretório no shell interativo.
    exe_dir = os.path.dirname(os.path.abspath(path))
    parts = [p for p in path_value.split(os.pathsep) if _abspath(p) != exe_dir]
    parts.insert(0, exe_dir)
    run_env["PATH"] = os.pathsep.join(parts)
    try:
        result = subprocess.run(
            [path, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            env=run_env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, f"{type(exc).__name__}: {exc}"
    output = (result.stdout or b"").decode("utf-8", "replace").strip()
    return result.returncode == 0, output[:400]
