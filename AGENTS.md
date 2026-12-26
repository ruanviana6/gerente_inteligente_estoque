# Operação autônoma do agente

Esta seção manda na forma de trabalhar. O histórico abaixo continua valendo. Se uma autorização antiga conflitar com a regra permanente, vale esta seção.

## Pode fazer sem pedir de novo

- Ler o repositório, a documentação e a CI.
- Criar branch, corrigir defeito, refatorar sem mudar regra de negócio e adicionar teste.
- Rodar `python scripts/verificar_agente.py` e os testes do CI.
- Se um teste falhar, ler o erro, corrigir a causa e enviar outro commit. Não apague o teste para a suíte passar.
- Abrir pull request para `implementacao/web-supabase` com o modelo em `.github/PULL_REQUEST_TEMPLATE.md`.

## Não pode

- Publicar em produção (merge em `implementacao/web-supabase`) sem a tarefa atual pedir a publicação e sem a CI verde, inclusive a verificação da versão quando o fluxo existir.
- Gravar token, senha ou segredo em código, teste, log, commit ou argumento de comando.
- Escrever no GestãoClick. O cliente em `integracoes/gestaoclick.py` só faz GET. `GESTAOCLICK_ENABLED` nasce falso e só libera consulta.
- Ligar `integracoes/flags.py`. Escrita de pedido, emissão de nota e alteração de estoque ou cadastro no ERP permanecem desligadas no código, sem variável de ambiente.
- Migração irreversível, exclusão de dado real, troca de Secrets, conta Master ou política de acesso.
- Tratar cenário fictício como número da loja.

## Comandos

Estão em [docs/COMANDOS.md](docs/COMANDOS.md). Atalho: `python scripts/verificar_agente.py`.

## Onde está o resto

Não copie estas páginas para outro arquivo.

| Assunto | Onde |
|---|---|
| Regras de cálculo e alerta | [docs/regras-de-negocio.md](docs/regras-de-negocio.md) |
| Contrato e ativação da API | [docs/CONTRATO_GESTAOCLICK.md](docs/CONTRATO_GESTAOCLICK.md), [docs/ATIVACAO_GESTAOCLICK.md](docs/ATIVACAO_GESTAOCLICK.md) |
| Sincronização | [docs/SINCRONIZACAO_AUTOMATICA.md](docs/SINCRONIZACAO_AUTOMATICA.md) |
| Publicação e volta atrás | [docs/PUBLICACAO.md](docs/PUBLICACAO.md), [docs/ROLLBACK.md](docs/ROLLBACK.md) |
| O que o GitHub ainda pede ao dono | [docs/PERMISSOES_GITHUB.md](docs/PERMISSOES_GITHUB.md) |
| Fila técnica | [docs/BACKLOG_TECNICO.md](docs/BACKLOG_TECNICO.md) |

## Diretriz atual: somente vendas de produtos e prévia segura de catálogo


O usuário desativou PDV/vendas de balcão na operação atual. A prévia de vendas
e o conector de sincronização recusam `tipo=vendas_balcao`; não reintroduzir
essa modalidade por UI ou Secrets sem nova decisão e testes.

Para concluir o sistema, o catálogo e saldo por loja também devem vir da API
de leitura GestãoClick, com correspondência de produtos, variações e unidades.
A primeira implementação de `GET /produtos` é somente prévia Master, sem
persistência nem atualização de estoque. O ID da linha de estoque retornada
em `variacoes[].id` não deve ser confundido automaticamente com ID do item
de venda. Comparar amostras com ERP e manter os dados desconhecidos antes
da carga real. Preservar RLS, conta Master, Secrets, histórico e custo zero.
Nenhuma chamada de escrita no ERP é permitida.

## Sincronização automática autorizada em 16/11/2026

O proprietário pediu atualização automática independente do navegador e histórico
de até 732 dias. Esta decisão substitui a restrição anterior de sincronização
exclusivamente manual. A autorização não dispensa validar o contrato, loja,
campos e situações reais. O executor usa credencial delegada por automação,
com aprovação Master, escopo, concessão e RPCs fechadas; nunca senha Master,
JWT fabricado ou service_role para sincronizar. Consultas ERP continuam GET-only.
Não executar consultas, treino ou cargas pesadas na navegação Streamlit.
Preservar limites, RLS, histórico e cobertura desconhecida. Agendamento não
comprova abrangência integral. A migração deve passar no banco descartável e
ter backup verificável antes da produção. O cron GitHub precisa existir na
branch padrão, mas faz checkout da branch publicada implementacao/web-supabase.
Consultar docs/SINCRONIZACAO_AUTOMATICA.md; nunca declarar carga real concluída
apenas porque o código, a configuração local ou os testes fictícios passaram.

## Leitura real autorizada em 13/11/2026

O proprietário autorizou conectar a API de leitura e confirmou na Referência
a base `https://api.gestaoclick.com`. O endereço `/mcp` é outro protocolo e não
é a base do cliente REST. O arquivo OpenAPI não é obrigatório: um contrato
equivalente, fechado e conferido na documentação oficial pode substituí-lo.
Isso não dispensa confirmar campos, filtros, situações, lojas e cobertura.
As chaves permanecem exclusivamente nos Secrets. Diagnóstico exige Master,
permissão, consentimento e vínculo explícito da organização nos Secrets; não
faz importação nem consulta ao navegar. Não executar testes com chaves no Git
ou em argumentos de comandos. Fiscal real continua bloqueado, sem emissão.
Esta diretiva atualiza a proibição temporária de leitura real abaixo.

## Regra vigente de 12/11/2026: cadastro por loja, sem emissão

O usuário substituiu o modelo de duas APIs por UMA API GestãoClick com lojas.
Origem: FLT Comércio (atacado). Destino: Flagship - Flatter (varejo).
A única escrita fiscal futura permitida é CADASTRAR a NF-e diretamente na loja
de destino, sem criar venda/pedido. A emissão é SEMPRE MANUAL no ERP. Nenhuma
flag pode habilitar emissão automática. O cliente analítico continua GET-only.
Manter a aba Automação / Notas Fiscais com frete e contribuinte manuais, prévia,
confirmação de cadastro e histórico. Preservar login após F5/reabertura.
IDs reais de lojas dependem do contrato e da consulta oficial; não inferir por nome, posição ou CNPJ.
Não versionar dados empresariais da imagem fornecida. Credencial única protegida.
Continuam bloqueados integração real, pedidos/vendas no varejo, alteração de
cadastros/saldos, cancelamento, exclusão, inutilização e qualquer emissão.
Esta regra substitui menções anteriores a duas APIs ou a criar E emitir notas.
Não editar migrações já aplicadas; preservar registros legados e identificá-los.
Consultar docs/CHECKLIST_ATIVACAO_API_GESTAOCLICK.md antes da integração real.

# Instruções para agentes de programação — Gerente Inteligente de Estoque

## Consolidação fiscal DEMO e Visão Geral, autorizada em 11/11/2026

O proprietário autorizou implementar e publicar as Issues #20/#21 com o PR #1
do repositório automacao_nf-e. Esta diretiva atualiza as restrições históricas:
o cliente analítico do Gerente permanece estritamente GET-only. Somente um
executor fiscal ISOLADO poderá futuramente criar/emitir NF-e exclusivamente no
Varejo, após OpenAPI validado e nova autorização real. Atacado será sempre leitura.
Nesta execução só DEMO: nenhuma chamada real ao GestãoClick, criação de pedido,
edição de cadastro/estoque, cancelamento, inutilização, exclusão ou correção de NF-e.
Não armazenar nem baixar XML/PDF. Não apagar documentos históricos. Supabase
existente é a única base operacional; Python fornece contratos e testes, não
outro motor fiscal produtivo. Edge Function sob demanda é a opção prioritária.
O proprietário autorizou alterações rotineiras, commits, merges, deploy DEMO e
migrações aditivas após backup/restauração e validação. Preservar Master, Secrets,
usuários, dados e branch implementacao/web-supabase. Sem serviços pagos.

## Autorização de integração e publicação em 11/11/2026

O proprietário confirmou a URL `https://estoqueinteligente-flatter.streamlit.app/`
e a branch publicada `implementacao/web-supabase`. Autorizou integrar PRs #12/#13
e a Issue #11, resolver incompatibilidades, executar testes, merges, deploy e
migrações não destrutivas com backup e validação. Esta autorização substitui as
restrições temporárias de merge/deploy/migração abaixo. Preservar todos os dados,
a conta Master e os Secrets; não mudar a branch do Streamlit nem recriar o app.
Continuam proibidos serviços pagos, escrita no GestãoClick e uso de dados reais
sem contrato, finalidade e validação autorizados. Não declarar publicação
funcional sem conferir a versão e os fluxos no endereço real. O registro da
integração deve distinguir testes descartáveis da validação produtiva.

## Escopo atual autorizado em 10/11/2026

O pedido de execução final autoriza preparar o conector GestãoClick de leitura,
sincronização manual Master e a primeira Inteligência de Vendas determinística.
Esta autorização substitui as proibições temporárias de implementação abaixo;
a regra permanente de nunca escrever no ERP continua integralmente válida.
Não ativar consultas reais sem contrato OpenAPI conferido, credenciais protegidas,
autorização da empresa, reconciliação e autorização explícita da carga completa.
Não fazer merge, deploy, alteração de Secrets ou migração produtiva automaticamente.
Base: implementacao/web-supabase. Preservar Flatter, motor e segurança existentes.
As novas análises usam trends.view e não incluem indicadores financeiros.

## Diretiva de execução integral aprovada em 28/10/2026

O proprietário autorizou o **desenvolvimento da versão web completa** antes de conectar a API GestãoClick. O Codex deve ler e executar:
1. `docs/EXECUCAO_CODEX.md`: implementação, migração, login Master, permissões, painel web, insights, relatórios, deploy com dados fictícios e correções.
2. `docs/REVISAO_FINAL_CODEX.md`: **segunda tarefa independente**, revisão do projeto atualizado, testes funcionais, de integração e de segurança, correção dos defeitos e verificação da URL publicada.

Supabase aprovado: projeto `gerente-inteligente-estoque`, ref `csiqpzoudruzppfbpqqx`, região `sa-east-1` (São Paulo), plano gratuito desejado. **Não criar outro projeto**. O banco estava vazio no diagnóstico.

A implementação deverá ocorrer em branch/PR própria, verificando tanto a `main` quanto os requisitos mais recentes na branch `docs/web-unica-privada`. Não executar trabalho simultâneo que conflite com outro agente. O proprietário quer o app funcionando, mas segredos e operações nos painéis externos podem exigir sua participação. Não prometer deploy/testes concluídos sem evidência.

**Registro histórico: a integração real ficou fora daquela entrega.** O proprietário fornecerá acesso à API somente após o web estar validado. Pedidos em andamento, cestas de produtos e sazonalidade avançada continuam no backlog posterior. Não alterar ERP nem usar dados reais nesta fase.

## Regra permanente: GestãoClick SEMPRE somente leitura

**Regra do proprietário, inclusive depois da integração com a API:** o cliente analítico do Gerente **nunca pode modificar nada no GestãoClick**. A integração será **unidirecional**: GestãoClick → Gerente (consulta/sincronização de dados), sem envio de comandos operacionais de volta ao ERP.

- Permitido: autenticar-se na API autorizada, consultar produtos, saldo, vendas, pedidos, fornecedores e histórico que a API realmente disponibilizar; armazenar cópia analítica e snapshots no **próprio banco Supabase** do gerente.
- Proibido em qualquer fase: criar, editar ou excluir produtos, preços, clientes, vendas, pedidos, status, reservas, movimentações, saldos, compras, notas fiscais ou qualquer outro objeto do GestãoClick. Não realizar baixa nem estorno no ERP.
- Não implementar endpoints de escrita, rotinas de sincronização reversa, callbacks/webhooks que alterem o ERP, nem botões administrativos de "aplicar sugestão" no GestãoClick. Recomendações e simulações só geram informações e ações **internas ao gerente**.
- Usar credencial de API com escopo somente leitura **se o GestãoClick disponibilizar**; em qualquer caso restringir o cliente de integração aos métodos/endpoints comprovadamente de consulta. Operações de escrita HTTP (POST/PUT/PATCH/DELETE para mutação) ficam bloqueadas na camada de integração.
- Os status `em andamento`, `em separação` e `concretizada` são **observados**, nunca modificados pelo gerente. Quando a operação do ERP já descontou o estoque, o gerente não realiza segunda baixa.
- Criar testes que verifiquem que as rotinas de importação/sincronização/relatórios/simulações **não disparam mutações na API**. Registrar erros e divergências no banco interno, para conferência humana no sistema oficial.
- O sistema pode criar/alterar **seus próprios** usuários, permissões, indicadores, relatórios e histórico no Supabase. A proibição de escrita aplica-se ao **GestãoClick**, não ao banco interno do gerente.
- Não interpretar "integração futura" como autorização futura para escrita. Nenhum componente deve prever escrita no GestãoClick como requisito ou atalho.

## Objetivo e limites permanentes
- Ferramenta **pessoal e gratuita** para apoiar a rotina de estoque dentro de uma empresa; **não** é um ERP, SaaS nem produto comercial.
- **Decisão mais recente: a aplicação oficial será única, acessível via web e com acesso autorizado por usuário.** Não manter duas instalações operacionais (local + demo pública). Consulte `docs/PLANO_WEB_PRIVADO.md` antes de alterar hospedagem, autenticação, dados ou interface.
- O GestãoClick é e continuará sendo a fonte operacional oficial. No estado atual o aplicativo só utiliza demonstração fictícia ou CSV local. **Não conecte a API antes da etapa autorizada e NUNCA escreva no ERP, inclusive após a integração.**
- A preparação fiscal DEMO foi autorizada na diretiva atual acima. Nenhuma emissão real está autorizada.
- Mantenha a solução simples e gratuita. Arquitetura-alvo: Python + Streamlit Community Cloud privado + PostgreSQL Supabase Free + autenticação e autorização por usuário. O código atual usa SQLite local, mas **SQLite não é solução de persistência na nuvem**. Evite dependências, serviços pagos e múltiplos ambientes de uso sem justificativa.

## Estilo de comunicação e apresentação
- Escreva **sempre em português brasileiro**, em tom simples, direto, natural e amigável.
- No `README.md`, apresente a motivação de forma humana, preferencialmente em primeira pessoa. Não faça o projeto parecer grandioso, corporativo, uma startup ou um produto comercial.
- **Não use travessão (—) no README**. Prefira ponto, vírgula, dois-pontos ou frases separadas.
- Explique o uso de Vibe Coding e IA com transparência, sem exageros ou autopromoção.
- Mantenha o README bem estruturado, mas com frases curtas, sem linguagem excessivamente formal e sem promessas de funcionalidades ainda não validadas.

## Onde consultar o contexto
- `README.md`: propósito, funcionalidades e uso público.
- `docs/CONTEXTO_CODEX.md`: visão do produto, prioridades, histórico de decisões e plano de evolução. Consulte ao planejar novas funcionalidades.
- `docs/PLANO_WEB_PRIVADO.md`: decisão atual sobre aplicativo web único, acesso individual e banco persistente.
- `docs/regras-de-negocio.md`: fórmulas e restrições do domínio. Consulte ao alterar cálculos.
- `config.py`: parâmetros, limites e janelas vigentes. Consulte ao alterar o semáforo.
- `motor.py`: lógica de demanda, cobertura, reposição e classificação.
- `dados.py` / `storage.py`: contratos de importação, validação e persistência.
- `app.py`: interface Streamlit; não duplique cálculos de domínio nela.

## Regras de engenharia
- Separe interface, cálculo, validação, armazenamento e futura integração.
- Código Python claro, tipado quando útil, com nomes expressivos, funções de responsabilidade definida e **docstrings em português explicando o que cada função faz, por que existe e a lógica importante**. Comente blocos não óbvios; evite comentários redundantes linha a linha.
- Priorize soluções determinísticas e explicáveis; **não adicione ML apenas para ter IA**.
- Crie ou atualize testes para cada regra crítica, cenário de borda e correção. Não altere fórmulas para fazer um teste passar sem justificar a regra.
- Não alegue que testes ou execução visual passaram sem executá-los. Se não puder executar, informe o impedimento e o comando de validação.
- Preserve a autoria e a transparência do uso de **Vibe Coding com IA** no README.

## Regras de pedidos e análises futuras, não implementar nesta fase
- O usuário informou os status de pedido **em andamento**, **em separação** e **concretizada**. `em andamento` **não baixa estoque**; os demais já têm impacto no estoque do GestãoClick.
- Não tratar `em andamento` como venda fechada; mostrar impacto **potencial** em cenários separados, sem alterar o saldo oficial ou registrar baixas.
- Ao mudar de `em separação` para `concretizada`, não efetuar nova baixa. Se o saldo do ERP já reflete o movimento, não subtrair novamente.
- Somente depois da versão web estável, login/permissões e validação dos dados reais da integração, estudar cenários de conversão, análise de cesta de produtos comprados juntos e sazonalidade.
- Não inventar taxa de conversão, recomendação sazonal ou associação sem histórico, amostra e validação adequados. Consulte `docs/PEDIDOS_E_PADROES_FUTUROS.md` para o escopo.
## Invariantes de estoque
- Cobertura depende de demanda diária **elegível**; não trate ruptura comprovada como zero de demanda. Ausência de snapshot não prova disponibilidade e não autoriza inventar demanda perdida.
- Sem histórico de vendas não significa automaticamente produto parado. Separe **status por cobertura** de **risco de faltar antes do prazo do fornecedor**.
- Compra sugerida considera demanda média, prazo, estoque de segurança, saldo, reservas e pedidos pendentes; mostre a justificativa e não execute compras.
- Defina claramente se os valores financeiros são a custo ou receita; não invente custos ausentes.
- Importações CSV do MVP são **completas**, não incrementais. Não presuma formato nativo específico do GestãoClick sem validar exemplos/autorização.

## Autenticação e autorização aprovadas para a web
- Login com **e-mail e senha via Supabase Auth**, nome de usuário apenas para exibição; não criar sistema próprio de senhas.
- O usuário proprietário terá o papel **Master**, atribuído em procedimento administrativo seguro, sem permitir promoção pela UI.
- Apenas o Master poderá gerenciar usuários, ativar/desativar contas e conceder/revogar **permissões individuais por funcionalidade**. Perfis possíveis: Master, Administrador, Operador e Visualizador.
- Cadastro público desligado; padrão negar acesso. Verificar autorização tanto na tela quanto na operação com banco e testar RLS/grants de todas as tabelas expostas.
- Não usar chave administrativa do Supabase para as consultas comuns. A Master UI deve manter auditoria de mudanças e impedir escalação de privilégio.
- Atenção ao SMTP padrão do Supabase: não prometer envio de convites ou recuperação de senha para usuários externos sem configurar serviço compatível.
- Consulte o plano atualizado em docs/PLANO_WEB_PRIVADO.md, que substitui a antiga sugestão de OIDC como login padrão.

## Relatórios automáticos planejados
- O plano futuro inclui relatório **mensal de vendas e estoque por e-mail**, com dados do mês anterior e controle do Master. Consulte `docs/RELATORIOS_EMAIL.md`.
- Permissões específicas: `reports.view`, `reports.export`, `reports.receive`, `reports.manage`. Validar acesso do destinatário aos indicadores na geração e antes do envio; informação financeira exige `finance.view`.
- Não enviar dados empresariais sem autorização. Não presumir que Supabase Auth envia e-mails de relatórios; exigir provedor de entrega e agendamento próprios, segredos protegidos, idempotência e histórico de falhas.
- Não implementar nem ativar envios automáticos sem concluir autenticação, autorização e testes.

## Segurança e controle de alterações
- Repositório público e futuro app web: **nunca** versionar dados comerciais, CSV reais, SQLite, backups, dados pessoais, notas fiscais, tokens ou `.env`.
- Usar informações reais da empresa requer autorização; o futuro aplicativo web deve ser privado, com autenticação, autorização e dados protegidos. Não publicar o aplicativo SQLite atual como serviço real.
- Para a futura API, consultar primeiro a documentação oficial e permissões da conta; leitura estrita e permanente, sem qualquer escrita no ERP; segredos sempre fora do Git.
- Antes de mudanças amplas, fazer diagnóstico e plano curto; preferir alterações pequenas em branch/PR, preservar comportamento validado e explicar trade-offs.
- Rodar quando aplicável: `python -m pytest`, `ruff check .` e `streamlit run app.py`. Testar com dados fictícios.
- O proprietário autorizou desenvolver e preparar/publicar o único app web **com dados fictícios**, após testes; publicar depende de acesso real à conta Streamlit e secrets configurados. Não mesclar na `main`, usar dados reais ou operar integrações externas/ERP sem aprovação explícita. Evitar tarefas com cobrança.

## Tarefa atual recomendada
Realizar a **implementação integral em etapas**, com diagnóstico/testes antes de cada modificação, seguindo `docs/EXECUCAO_CODEX.md`. Ao finalizar, solicitar execução da auditoria separada `docs/REVISAO_FINAL_CODEX.md`. Verificar URL e CI; não apresentar um trabalho incompleto como concluído.

