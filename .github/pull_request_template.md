## Escopo e causa-raiz

- **O que mudou:** 
- **Por que / causa-raiz:** 

## Checklist de verificação

- [ ] **Escopo / causa-raiz:** mudança enxuta, focada no problema descrito e apontando para `implementacao/web-supabase`.
- [ ] **Somente leitura no GestãoClick preservado:** apenas `GET` permitido na integração ERP e módulo fiscal mantido em modo manual/DEMO.
- [ ] **Nenhum segredo exposto:** zero chaves, tokens, `SYNC_JOB_CONFIG_JSON`, CNPJs/dados reais de clientes ou `.env` no código, logs e PR.
- [ ] **Testes rodados e checks verdes:** `ruff check .` e `python -m pytest` aprovados localmente e todos os checks do GitHub Actions verdes antes do merge.
- [ ] **Impacto visual / UX conferido:** tema Stitch dark graphite + terracotta, navegação fluida sem checkboxes burocráticos, sessão persistente (`F5`) e seletores Playwright preservados (ou "N/A — sem alteração de interface").
