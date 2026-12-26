# Fila técnica

Não é escopo comercial novo. É o que ainda impede o agente de tratar o site como rotina fechada.

1. Leitura automática do GestãoClick continua dependente do segredo e da variável descritos em [docs/PERMISSOES_GITHUB.md](PERMISSOES_GITHUB.md). Sem isso o painel usa o último lote gravado.
2. Catálogo, saldo e vendas ainda não fecham loja a loja no painel quando a sincronização não gravou a loja.
3. Sazonalidade só é declarada com dois anos do mesmo mês. Não inventar estação.
4. A previsão que escolhe o método roda no produto aberto ou em `scripts/avaliar_previsoes.py`, não no catálogo inteiro a cada clique.
5. O aviso de estoque baixo vale na sessão do navegador. Persistir o limite por organização exigiria migração aditiva, com backup, e não está feito.
