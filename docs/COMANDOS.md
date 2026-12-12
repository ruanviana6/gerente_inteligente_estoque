# Comandos

Python 3.11 ou 3.12, o mesmo do CI. Não passe token em argumento.

```bash
python -m pip install -r requirements.txt
python scripts/verificar_agente.py
python -m ruff check .
python -m pytest -ra
python -m scripts.run_sync --check
```

`run_sync --check` só valida o formato da configuração já presente no ambiente. Não use `--run` sem a autorização Master e o segredo do executor fora do Git.

A suíte completa, o banco descartável, o pip-audit e a interface rodam em `.github/workflows/tests.yml` e `.github/workflows/flatter.yml`. Não crie um segundo workflow para a mesma verificação.
