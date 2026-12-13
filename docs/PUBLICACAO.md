# Publicação

A produção é a branch `implementacao/web-supabase` no app [estoqueinteligente-flatter.streamlit.app](https://estoqueinteligente-flatter.streamlit.app/). Merge nessa branch publica. Não publique sem a tarefa pedir e sem a CI verde.

1. A versão pública está em `web/release.py`, no atributo `data-flatter-release` da tela de entrada.
2. O workflow `.github/workflows/publicacao.yml` lê essa versão e confere o endereço real: login visível, sem tabela e sem indicador para quem não entrou.
3. Se a primeira tentativa falhar com o app dormindo, rode o workflow de novo e leia o log antes de concluir.
4. Secrets ficam no Streamlit e no ambiente `sincronizacao` do GitHub. Não vão para o repositório.

Detalhe antigo da primeira publicação: [docs/INTEGRACAO_WEB_20261111.md](INTEGRACAO_WEB_20261111.md). Volta atrás: [docs/ROLLBACK.md](ROLLBACK.md).
