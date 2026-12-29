"""Contagem da prévia de vendas sem guardar o conteúdo dos pedidos."""


def resumir_fila(linhas):
    """Só inclui documentos cujas linhas estão todas em separação."""
    grupos = {}
    for linha in linhas:
        chave = (linha["source_id"], linha["store_id"], linha["document_id"])
        grupos.setdefault(chave, []).append(linha["status"])
    aptos = [g for g in grupos.values() if set(g) == {"separating"}]
    return {
        "linhas": len(linhas),
        "pedidos": len(aptos),
        "itens": sum(map(len, aptos)),
        "mistos": sum(len(set(g)) > 1 for g in grupos.values()),
    }
