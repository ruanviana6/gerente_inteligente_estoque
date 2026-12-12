# O que só o dono do GitHub liga

O agente não altera proteção de branch, ambiente, segredo nem variável. Caminhos do repositório `ruanviana6/gerente_inteligente_estoque`:

| O quê | Onde | Como deixar |
|---|---|---|
| Exigir CI antes do merge em `implementacao/web-supabase` | [Settings → Rules → Rulesets](https://github.com/ruanviana6/gerente_inteligente_estoque/settings/rules) ou [Branches](https://github.com/ruanviana6/gerente_inteligente_estoque/settings/branches) | Pedir os checks `qualidade (3.11)`, `qualidade (3.12)`, `dependencias` e `desempenho` |
| Segredo do executor de sincronização | [Settings → Secrets and variables → Actions](https://github.com/ruanviana6/gerente_inteligente_estoque/settings/secrets/actions) | `SYNC_JOB_CONFIG_JSON` no ambiente `sincronizacao`, nunca no código |
| Ligar o cron de leitura | [Settings → Secrets and variables → Actions → Variables](https://github.com/ruanviana6/gerente_inteligente_estoque/settings/variables/actions) | `SYNC_SCHEDULER_ENABLED` = `true` só depois da amostra real aprovada pelo Master |
| Ambiente da sincronização | [Settings → Environments](https://github.com/ruanviana6/gerente_inteligente_estoque/settings/environments) | Ambiente `sincronizacao` com o segredo acima |
| Secrets do app | Streamlit Cloud → app → Settings → Secrets | Continham a conta e o GestãoClick. Não copiar para o GitHub |

Enquanto `SYNC_SCHEDULER_ENABLED` não for `true`, o workflow `.github/workflows/sincronizacao.yml` continua agendado e a execução aparece como ignorada. Isso é o comportamento seguro, não uma falha do código.
