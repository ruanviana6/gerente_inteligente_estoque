# Entrega parcial: Gerente de decisão diária (02/12/2026)

Status: **parcial**. A lógica de domínio e os cenários estão prontos e testados
localmente. A interface, a migração e a publicação ainda NÃO foram feitas.
Não declarar o site pronto para o gestor.

## O que foi verificado (código e suíte local)

- Branch publicada `implementacao/web-supabase` clonada; suíte original passou 100% antes das mudanças.
- O resumo da Visão Geral é publicado por `dashboard_publish` com contrato fechado
  (7 chaves, só números, 32 KiB). Por isso hoje ele traz contagens, sem lista de
  produtos, sem evidência por produto e sem data de cada fonte.
- `planejamento.simular_cenario` projeta `demanda × 30` sem medir erro. Não havia
  referência de média móvel nem backtest. O scikit-learn só é usado em modelos comerciais.

## O que foi implementado

| Arquivo | Função |
|---|---|
| `web/alertas_produto.py` | `selecionar_indicador` (lista e contagem da mesma regra), `gerar_alertas` (produto, loja, evidência, período, data do saldo, ação), `estado_saldo` (zero, desconhecido, desatualizado). |
| `reposicao/explicacao.py` | Passo a passo da sugestão: saldo, reservas, pendentes (não é recebido), demanda elegível, cobertura, prazo, segurança, alvo, quantidade; lista dados essenciais faltantes. |
| `previsao/demanda.py` | Média móvel (mesmo critério do motor), Croston/SBA para demanda intermitente, backtest em origem móvel com janelas de ruptura descartadas, troca de método só com ganho de WAPE de 5% ou mais; motivo explícito quando os dados são insuficientes. |
| `tests/test_cenarios_gestor.py` | Cenários fictícios com valores calculados à mão: saudável, ruptura, acaba antes da entrega, compra pendente, excesso, vendas esporádicas, sem histórico, saldo desatualizado, venda duplicada, mesmo produto em duas lojas. |
| `tests/test_previsao_demanda.py` | Previsão e backtest. |

Defeito encontrado e corrigido durante os cenários: a média móvel da previsão
usava as últimas 30 observações elegíveis e dava 3,3 un./dia onde o painel dava
5,0 (ruptura com histórico anterior vazio). Agora usa 30 dias corridos sem ruptura, como o motor.

## Pendências (precisam de decisão ou sessão do proprietário)

1. **Migração aditiva** (nova tabela de alertas por produto, com RLS e RPC própria,
   sem alterar `dashboard_publish`). Exige backup, banco descartável e aplicação em produção.
2. **Interface**: abrir a lista do indicador na Visão Geral (mesma loja e filtros),
   badges visuais para zero, desconhecido e desatualizado, lista de prioridades ao lado do flash,
   bloco de previsão e explicação na Reposição, teste em celular.
3. **Pré-cálculo** da previsão em processo explícito (Master ou agendador), nunca na navegação.
4. **Atualidade por fonte** (catálogo, saldo, vendas por loja): depende da leitura de `integration_sources`
   e dos registros de sincronização reais.
5. **PR, CI, merge e conferência da URL publicada**: exigem token do GitHub e acesso ao site.
6. **Medição de tempo de abertura** antes e depois: só possível contra a aplicação publicada.
7. **Histórico real**: a previsão só terá erro observado confiável com vendas reais suficientes.
