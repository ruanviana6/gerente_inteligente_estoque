# Sincronização automática de vendas e catálogo

O conector mantém o GestãoClick somente leitura. Ele atualiza linhas de vendas
no Supabase e a fotografia atual do catálogo/estoque da loja aprovada. Não
cadastra vendas, não emite notas, não lança movimentações e não altera saldos
no ERP. A fotografia de catálogo fica separada do motor de reposição: não
promove saldo ao motor nem cria vínculos SKU/produto por aproximação.

## O que mudou

- A consulta manual aceita até **732 dias inclusivos**, o dobro do limite anterior.
  Os mesmos limites são conferidos no leitor, no coordenador e no banco.
- A atualização automática roda em GitHub Actions, fora do Streamlit. Fechar o
  navegador, sair da conta ou a hibernação do app não interrompem o agendador.
- O Master aprova uma fonte, loja e contrato. O executor usa uma credencial
  dedicada; não recebe senha Master, JWT de usuário ou chave `service_role`.
- Cada execução lê uma janela de vendas de até 30 dias e consolida somente após
  validar todas as páginas, quantidades e identificadores. Não publica carga parcial.
- Depois da consolidação das vendas, consulta também `GET /produtos` com o
  `loja_id` autorizado. Confere paginação, IDs, nomes, saldos e variações e
  atualiza somente a fotografia atual do catálogo no Supabase.
- O catálogo automático aceita até 10.000 produtos/100 páginas, dentro do limite
  conjunto de 150 requisições e 180 segundos por job. Lotes sem nome, sem saldo,
  com saldo negativo, incompletos ou acima do limite não substituem a fotografia atual.
- Se a leitura do catálogo falhar depois do commit de vendas, o job não avança
  o checkpoint. A próxima execução retoma a fotografia do catálogo sem reler
  nem duplicar a janela de vendas já consolidada.
- A carga inicial percorre até 732 dias do mais recente para o mais antigo.
  As próximas janelas ficam disponíveis depois de uma hora, até completar a carga.
  Depois, a próxima janela é agendada a cada 15 minutos, respeitando o horário
  comercial de Fortaleza (08:00–18:00). O intervalo é fixo e validado no banco.
- A rotina alterna revisão recente com revisão histórica. A sobreposição de
  14 dias ajuda a recuperar alterações; um marcador de progresso recupera
  atrasos maiores que essa janela. Cancelamentos antigos dependem da revisão
  histórica, pois o filtro atual é a data da venda, não a data de alteração.

O banco não transforma uma carga automática em declaração de histórico completo.
`coverage_confirmed` permanece falso. Os indicadores continuam mostrando a
limitação de abrangência; HTTP 200 e contagens consistentes não comprovam que
a chave enxergou todas as vendas da empresa.

## Antes de ativar

1. Aplicar a migração aditiva de sincronização automática depois da validação
   em banco descartável e backup verificável. Não editar migrações anteriores.
2. Em **Administração → Integrações → Configuração e sincronização automática**,
   usar **Verificar configuração da sincronização**. O diagnóstico lista apenas
   nomes de configurações ausentes, sem mostrar seus valores e sem consultar o ERP.
3. Conferir fonte interna, ID real da loja, contrato de GET, nomes dos filtros,
   mapa de campos, situações, devoluções e instante de alteração. A chave
   GestãoClick também precisa ter permissão de consulta de produtos/estoque.
   As chaves de acesso sozinhas não permitem inferir campos ou status de vendas.
4. Preparar uma amostra real, com **DEMO desmarcado**, e comparar com o ERP.
   A demonstração fictícia não comprova a conexão ou a integridade dos dados reais.
5. Escolher o histórico e intervalo, confirmar a validação e ativar. O banco
   retorna uma credencial exclusiva do executor somente na criação ou rotação.
   A autorização fica registrada, mas ainda depende da configuração abaixo.

## Configuração protegida do executor

O workflow `.github/workflows/sincronizacao.yml` já existe na branch padrão
`main` e dispara a cada 15 minutos entre 08:00 e 18:00 no horário de Fortaleza.
Ele faz checkout explicitamente de `implementacao/web-supabase`; a aplicação
continua publicada nessa branch. O banco também agenda a próxima janela para
15 minutos após cada conclusão normal, evitando que o cron execute trabalho
fora da frequência configurada. Durante a carga histórica, a próxima janela
continua espaçada em 60 minutos para controlar o volume.

Em **GitHub → Settings → Environments → sincronizacao**, guardar um Secret
chamado `SYNC_JOB_CONFIG_JSON`. Ele contém um objeto JSON com:

- `SUPABASE_URL` e `SUPABASE_PUBLISHABLE_KEY` do projeto existente
  (chave `sb_publishable_` atual ou chave JWT legada `anon` ativa);
- `SYNC_JOB_SECRET`, credencial exclusiva gerada na ativação Master;
- as configurações `GESTAOCLICK_*` conferidas que já ficam protegidas no servidor:
  ativação, URL, tokens, organização, fonte, loja, um contrato, campos, situações
  e filtros. Os valores JSON internos continuam sendo strings JSON, como nos Secrets.

Não copiar `SUPABASE_BACKEND_SECRET`, senha Master nem chave administrativa.
O executor recusa chaves de configuração alheias à sua finalidade. Não colocar
esse objeto em arquivo versionado, Issue, PR, artefato de CI ou mensagem.

Em **Settings → Secrets and variables → Actions → Variables**, definir
`SYNC_SCHEDULER_ENABLED=true` somente depois de configurar o Secret e aprovar
a automação. Sem essa variável, nenhum cron consulta o ERP.

Em **Actions → Sincronização automática somente leitura → Run workflow**:

1. Executar primeiro o modo `check`: valida configuração, sem rede.
2. Executar `run`: processa uma única janela aprovada, se houver trabalho devido.
3. Conferir última execução e status no aplicativo. Um workflow verde em modo
   `check` não significa que vendas foram importadas; `not_due` também não.

O GitHub pode atrasar agendamentos e desativá-los em repositórios públicos sem
atividade. O painel mostra última conclusão e próxima janela; não há promessa
de tempo real. Não foi contratado plano pago nem criado mecanismo para impedir
artificialmente a hibernação do Streamlit.

## Segurança, retomada e cotas

A credencial do job só alcança RPCs fechadas. Cada etapa confere organização,
fonte, loja, contrato, Master aprovador ativo e concessão temporária. Alterar
o contrato exige nova aprovação; pausar ou trocar a credencial invalida o acesso.
O processo não fabrica sessões de usuário nem contorna RLS com chave administrativa.

Uma resposta perdida após o commit permite concluir o checkpoint sem reler o
ERP. Falhas anteriores não avançam a janela. Quando o conteúdo muda durante uma
tentativa, o staging descartável pode ser cancelado; o histórico consolidado é
preservado. Ausência de uma venda na resposta nunca é tratada como exclusão.

Por job: até 180 segundos, 150 requisições combinadas para vendas e catálogo,
10 mil registros por conjunto, 30 dias por janela de vendas e páginas internas
de cem linhas. O payload do catálogo tem limite próprio de 700 KB. Permanecem
os limites de bytes e validação estrita de paginação.
Um período acima do limite de volume é recusado; não se aceita truncamento silencioso.

O limite atual de mil execuções registradas por organização é verificado antes
de liberar nova consulta. Ao atingir a capacidade, o agendamento pausa com
`RUN_LIMIT`; execuções pendentes excessivas usam `RUNS_PENDING`. Nenhum histórico
é apagado automaticamente. É necessário revisar ocupação e política de retenção
com backup e autorização antes de ampliar esses limites.

## Correção da demonstração e do diagnóstico

O gerador anterior registrava alterações às 18h UTC no próprio dia, podendo
produzir datas futuras recusadas pelo banco. Além disso, a quantidade de um
mesmo documento mudava conforme o início da janela consultada. A demonstração
agora usa dados estáveis por data e 03h UTC, início do dia de Fortaleza.

O novo cenário usa uma fonte DEMO separada, preservando execuções antigas para
auditoria. DEMO não vem mais selecionado por padrão. Os erros de comunicação,
configuração e preparação apresentam orientações específicas sem expor corpos
HTTP, tokens ou dados comerciais.

Testes automatizados usam dados fictícios. A ativação real só pode ser declarada
depois de configurar o executor, validar o contrato e observar uma execução
real concluída no banco. A automação fiscal permanece independente e em DEMO.


## Escopo operacional: somente vendas de produtos (decisão de 16/11/2026)

A empresa não utiliza o módulo PDV/vendas de balcão na operação atual.
Por decisão do proprietário, **PDV fica desativado** na prévia, no leitor de
sincronização e no agendador. O sistema continua enviando o filtro explícito
`tipo=produto` nas amostras. Uma tentativa de configurar `tipo=vendas_balcao`
para importar dados é recusada antes de consultar o ERP. Não apagar dados,
registros históricos ou estruturas legadas de PDV; reativação futura exigiria
nova decisão e homologação.

A consulta automática do catálogo agora é feita pela API, mas a fotografia
permanece independente do motor de reposição. A integração não inventa vínculo
entre ID de produto, ID de variação e SKU de venda, não transforma ausência em
exclusão e não declara cobertura humana completa. O mapa de vendas, os status,
as devoluções e a abrangência da loja continuam sujeitos à validação do contrato
real da conta. Dados reais do ERP permanecem somente leitura.
