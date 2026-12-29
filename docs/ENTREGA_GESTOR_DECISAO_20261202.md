# Entrega: decisão diária do gestor (03/12/2026)

## O que o gestor encontra agora

1. **Visão Geral → "O que exige atenção hoje".** O botão "Ver produtos, motivos e recomendações" carrega a lista
   sob demanda (a abertura da página continua sem consulta pesada). Mostra a atualidade das fontes, o flash de
   insights (preservado e agora com os produtos mais urgentes), a lista de prioridades e os produtos de cada
   indicador, com o mesmo número e a mesma regra.
2. **Alerta → produto.** Cada alerta explica o motivo ("o saldo cobre 4 dias e o fornecedor leva 9"), o período, a data
   do saldo e a próxima ação, e leva à Reposição (ou ao Estoque, sem permissão de reposição) com o produto já selecionado.
3. **Reposição Inteligente.** Nova coluna "Demanda até a chegada", selo de saldo (zero, desconhecido, desatualizado),
   memória do cálculo e **previsão do produto** com método, erro observado, histórico, ruptura excluída e limitações.
4. **Estoque.** Mesmos selos e previsão no detalhe do produto.

## Validação

- Dados fictícios com resultados calculados à mão: `tests/test_cenarios_gestor.py`, `tests/test_previsao_demanda.py`,
  `tests/test_atualidade_lote.py`, `tests/test_gestor_fluxo_interface.py` (fluxo real na interface, permissões,
  descarte de cache por mudança de identidade, ausência de custos).
- Avaliação offline do portfólio: `python scripts/avaliar_previsoes.py`.

## Limites conhecidos

- A lista de produtos é carregada por clique, não pré-publicada no Supabase: evitei migração que não posso aplicar em
  produção. Uma tabela de alertas pré-calculados exigiria migração aditiva com backup.
- A previsão de um produto é calculada ao abri-lo (10 ms com 3.000 produtos); o erro por portfólio sai do script offline.
- Não há dado de vários locais por produto no painel: a coluna de loja mostra "Loja única" quando não existe.
- O erro das previsões só será confiável com histórico real suficiente; com poucas vendas, o WAPE por período curto é alto.
- Automação e notas fiscais ficaram fora do escopo desta entrega.
