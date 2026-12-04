# Entrega: quadro de prioridades e comercial didático (03/12/2026)

## O que mudou

1. **Reposição Inteligente**
   - Quadro **Prioridades e anomalias** no topo: métricas e tabela de produtos que
     precisam repor, podem acabar antes da entrega, estão em ruptura, excesso ou
     com dados a revisar — **sem escolher produto um a um**.
   - Leituras rápidas com evidência e botão opcional para a memória do cálculo.
   - A simulação de ciclo e o detalhe por produto continuam abaixo, como aprofundamento.

2. **Inteligência Comercial**
   - Resumo didático no topo (contagem por tipo de alerta e principais pistas)
     antes da lista detalhada.

## Automehoria

- Regras determinísticas e previsões avaliadas offline (`scripts/avaliar_previsoes.py`).
- Com mais histórico real, o erro observado (WAPE) e a escolha entre média móvel e
  Croston/SBA melhoram sozinhas quando a avaliação offline indicar ganho.
- Propostas internas registradas pelo gestor alimentam acompanhamento, sem escrita no ERP.
- Não há aprendizado automático em produção que altere o ERP ou invente demanda.

## Validação

- `tests/test_quadro_prioridades.py` (máscaras iguais aos indicadores).
- Cenários de ponta a ponta já existentes em `tests/test_cenarios_gestor.py`.

## Uso diário sugerido

1. Visão Geral → “Ver produtos, motivos e recomendações”.
2. Reposição Inteligente → ler o quadro de prioridades (filtro “Precisa repor”).
3. Conferir saldo, cobertura, prazo e sugestão na tabela.
4. Só abrir o detalhe se quiser a memória do cálculo ou a previsão.
5. Inteligência Comercial → ler o resumo de pistas e investigar no ERP o que importar.

## Uso diário na Visão Geral

Ao abrir o painel como Master com acesso à integração, cada loja autorizada usa
sua própria fotografia. Quando existe uma observação comercial, a lista apresenta
até vinte produtos, priorizando saldo fotografado zero e depois volume de saídas
observadas. Se houver somente catálogo, o painel identifica os itens com saldo
fotografado zero. Os dados vêm do Supabase e conservam as datas de coleta.

Na aba Reposição Inteligente, o quadro inicial agrupa produtos a repor, risco
antes da entrega, ruptura, excesso e itens a revisar. Quantidades sugeridas
dependem de um lote operacional válido e da permissão de reposição. As saídas
acumuladas usam os registros disponíveis até a data de referência. A comparação
sazonal considera dias equivalentes do mesmo mês em pelo menos dois anos anteriores.
Um histórico parcial deve ser conferido antes de interpretar o padrão.

Para ativar a carga real recorrente, siga
[SINCRONIZACAO_AUTOMATICA.md](SINCRONIZACAO_AUTOMATICA.md).
A configuração atual aceita 732 dias por carga inicial. Esse limite é independente
do total de dias de vendas que o ERP pode conter.
