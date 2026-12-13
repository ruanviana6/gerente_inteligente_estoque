# Volta atrás

Não apague dado, não rode migração reversa destrutiva e não troque Secrets para desfazer uma tela.

1. Abra um pull request que reverta o merge na branch `implementacao/web-supabase` (`git revert` do commit de merge, sem force push).
2. Espere a CI, incluindo a verificação da versão.
3. Depois do merge, o Streamlit republica essa branch. Confira `data-flatter-release` no endereço real.
4. Para parar a leitura automática sem apagar histórico: na administração, pause a atualização. No GitHub, deixe a variável `SYNC_SCHEDULER_ENABLED` diferente de `true`. O cron passa a pular a execução. O caminho está em [docs/PERMISSOES_GITHUB.md](PERMISSOES_GITHUB.md).
