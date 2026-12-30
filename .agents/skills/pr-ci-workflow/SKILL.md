---
name: pr-ci-workflow
description: Validar código localmente, abrir Pull Requests enxutas para implementacao/web-supabase, inspecionar logs do GitHub Actions, resolver reviews e garantir CI 100% verde antes do merge.
---

# PR & CI Workflow

Use esta skill antes de commitar, abrir/atualizar uma Pull Request, depurar falhas no GitHub Actions ou preparar um merge neste repositório.

## 1. Checklist obrigatório antes da PR

Execute e confirme localmente antes de enviar commits:

```bash
ruff check .
python -m pytest
```

- Quando houver mudança em layout, componentes Streamlit, login persistente ou seletores visuais, rode também o validador correspondente em `scripts/` (por exemplo, `python scripts/validar_interface_flatter.py --output /tmp/evidencias --strict-layout`).
- Revise `git status` e `git diff --staged` linha a linha para confirmar:
  - **Zero segredos ou PII**: nenhum token, chave Supabase, `SYNC_JOB_CONFIG_JSON`, CNPJ/cliente real, `.env`, dump ou captura com dado comercial.
  - **Somente leitura preservado**: nenhuma rota de escrita contra o GestãoClick e módulo fiscal mantido em modo manual/DEMO.
  - **Escopo enxuto**: PR apontando para a branch base `implementacao/web-supabase`, sem alterações colaterais fora do problema resolvido.

## 2. Abertura da PR e leitura dos checks no GitHub Actions

Abra a PR preenchendo todos os itens de `.github/pull_request_template.md`:

```bash
gh pr create -R ruanviana6/gerente_inteligente_estoque \
  --base implementacao/web-supabase \
  --head <sua-branch> \
  --title "<título curto e direto>" \
  --body "<corpo seguindo o template>"
```

Monitore os workflows obrigatórios (`Testes Python` e `Desempenho e interface Flatter`):

```bash
gh pr checks <numero-pr> -R ruanviana6/gerente_inteligente_estoque
gh run list -R ruanviana6/gerente_inteligente_estoque --branch <sua-branch> --limit 10 \
  --json databaseId,workflowName,status,conclusion
```

Se qualquer job falhar (`qualidade`, `dependencias`, `banco`, `supabase_local`, `executor-fiscal`, `navegador` ou `desempenho`), inspecione diretamente as etapas com erro sem adivinhar:

```bash
gh run view <run-id> -R ruanviana6/gerente_inteligente_estoque --json jobs \
  --jq '.jobs[] | {databaseId, name, conclusion}'
gh run view <run-id> -R ruanviana6/gerente_inteligente_estoque --log-failed | tail -200
```

Corrija a causa-raiz (nunca afrouxe asserções de segurança, RLS ou layout para mascarar falha) e adicione teste cobrindo a regressão.

## 3. Resolução de threads de review

Antes de considerar a PR pronta, liste comentários de revisão gerais e de linha:

```bash
gh pr view <numero-pr> -R ruanviana6/gerente_inteligente_estoque --json reviews,comments,reviewDecision
gh api repos/ruanviana6/gerente_inteligente_estoque/pulls/<numero-pr>/comments --paginate \
  --jq '.[] | {id, path, line, user: .user.login, body}'
```

- Trate cada apontamento técnico com commit limpo + teste correspondente.
- Confirme que nenhuma thread crítica ou solicitação de mudança (`CHANGES_REQUESTED`) ficou aberta sem solução verificada.

## 4. Gate inegociável de merge

- **Proibido fazer merge** com qualquer check em estado `pending`, `in_progress`, `queued`, `cancelled` ou `failure`.
- Só considere a entrega apta após `gh pr checks <numero-pr>` reportar **todos os checks aplicáveis verdes (`pass`)** no último commit da branch e a árvore estar limpa e atualizada em relação a `implementacao/web-supabase`.
