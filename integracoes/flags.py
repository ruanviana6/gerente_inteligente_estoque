"""Interruptores de operações sensíveis.

Nascem desligados e não leem variável de ambiente. Um agente não liga escrita no
ERP mudando um Secret. Consulta continua em GESTAOCLICK_ENABLED, que também nasce
falso, e o transporte em integracoes/gestaoclick.py só aceita GET.
"""
from __future__ import annotations

ESCRITA_PEDIDO = False
EMISSAO_NOTA = False
ALTERAR_ESTOQUE_ERP = False
ALTERAR_CADASTRO_ERP = False


def exigir_desligado(nome: str, valor: bool) -> None:
    """Recusa qualquer tentativa de tratar a operação como permitida."""
    if valor is not False:
        raise RuntimeError(f"{nome} permanece desligada. Não há autorização de escrita no ERP.")
