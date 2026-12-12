"""Verificação local do agente, sem rede, segredo ou banco real.

Repete o que a CI já exige no código: ruff e a suíte pytest. Se faltar
dependência, o processo termina com erro e a mensagem do que instalar.
Não corrige o teste sozinho: quem chama lê a falha e altera o código.
"""
from __future__ import annotations

import subprocess
import sys


def _rodar(comando: list[str]) -> int:
    print("+", " ".join(comando), flush=True)
    return subprocess.call(comando)


def main() -> int:
    falhas = 0
    falhas += _rodar([sys.executable, "-m", "ruff", "check", "."]) != 0
    falhas += _rodar([sys.executable, "-m", "pytest", "-ra", "--tb=line"]) != 0
    if falhas:
        print("Verificação do agente falhou. Corrija a causa e rode de novo. Não apague o teste.")
        return 1
    print("Verificação do agente passou.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
