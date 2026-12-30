#!/usr/bin/env python3
"""TermSwarm — ponto de entrada executável.

Uso:
    ./app.py            inicia o terminal gráfico
    ./app.py --help     opções de linha de comando
"""

import os
import sys

ROOT = os.path.dirname(os.path.realpath(__file__))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from main import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
