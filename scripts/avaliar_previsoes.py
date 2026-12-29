"""Avalia as previsões do portfólio FORA da navegação e resume o erro por padrão de demanda.

Uso (dados fictícios do projeto ou CSV autorizado, nunca produção sem autorização):
    python scripts/avaliar_previsoes.py            # cenário fictício reproduzível
    python scripts/avaliar_previsoes.py --produtos produtos.csv --vendas vendas.csv

Para cada produto: horizonte = prazo do fornecedor, treino só no passado, erro medido em
períodos posteriores. Compara o método escolhido com a média móvel e informa quantos
produtos não têm dados suficientes. A saída não contém nomes, custos nem identificação.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

SCRIPT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPT_ROOT))

import pandas as pd  # noqa: E402

from dados import carregar_de_csv, gerar_dados_exemplo  # noqa: E402
from motor import gerar_painel  # noqa: E402
from previsao.lote import prever_produto  # noqa: E402


def avaliar(produtos: pd.DataFrame, vendas: pd.DataFrame, snapshots: pd.DataFrame, referencia: pd.Timestamp) -> dict:
    """Roda a previsão de todos os produtos e agrega por padrão de demanda."""
    painel = gerar_painel(produtos, vendas, snapshots, hoje=referencia)
    grupos: dict[str, list] = defaultdict(list)
    insuficientes = 0
    for linha in painel.itertuples(index=False):
        previsao = prever_produto(vendas, snapshots, str(linha.codigo), referencia.date(), int(linha.prazo_entrega_dias))
        if previsao.demanda_esperada is None:
            insuficientes += 1
            continue
        grupos[previsao.padrao].append(previsao)
    por_padrao = {}
    for padrao, itens in sorted(grupos.items()):
        medidos = [p for p in itens if p.avaliacao and p.avaliacao.wape is not None]
        ref = [p.referencia.wape for p in medidos if p.referencia and p.referencia.wape is not None]
        por_padrao[padrao] = {
            "produtos": len(itens), "com_erro_medido": len(medidos),
            "wape_metodo_usado": round(sum(p.avaliacao.wape for p in medidos) / len(medidos), 3) if medidos else None,
            "wape_media_movel": round(sum(ref) / len(ref), 3) if ref else None,
            "usaram_croston": sum(1 for p in itens if p.metodo == "croston_sba"),
        }
    return {"referencia": referencia.date().isoformat(), "produtos": len(painel),
            "sem_dados_suficientes": insuficientes, "por_padrao": por_padrao}


def main() -> None:
    """Lê os dados, avalia e imprime o resumo em JSON."""
    analise = argparse.ArgumentParser(description=__doc__)
    analise.add_argument("--produtos", type=Path)
    analise.add_argument("--vendas", type=Path)
    args = analise.parse_args()
    if bool(args.produtos) != bool(args.vendas):
        analise.error("Informe --produtos e --vendas juntos.")
    if args.produtos:
        produtos, vendas = carregar_de_csv(args.produtos.read_bytes(), args.vendas.read_bytes())
        snapshots = pd.DataFrame({"codigo": [], "data": pd.to_datetime([]), "estoque": []})
        referencia = pd.Timestamp(vendas["data"].max())
    else:
        produtos, vendas, snapshots = gerar_dados_exemplo()
        referencia = pd.Timestamp(vendas["data"].max())
    print(json.dumps(avaliar(produtos, vendas, snapshots, referencia), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
