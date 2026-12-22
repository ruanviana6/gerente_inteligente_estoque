"""Executa uma janela de sincronização autorizada fora da navegação Streamlit."""

from __future__ import annotations

import argparse
import json
import os

from integracoes.gestaoclick import parse_json_seguro
from sincronizacao.automatic import executar_sincronizacao, validar_configuracao
from web.api import SupabaseAPI


def _diagnostico_json_seguro(raw: str) -> dict:
    """Identifica sintaxe/duplicidade sem exibir valores do segredo."""
    duplicadas: set[str] = set()

    def objeto(pairs):
        resultado = {}
        for chave, valor in pairs:
            if chave in resultado:
                duplicadas.add(chave)
            resultado[chave] = valor
        return resultado

    try:
        parsed = json.loads(raw, object_pairs_hook=objeto)
    except json.JSONDecodeError as exc:
        return {"kind": "invalid_syntax", "line": exc.lineno, "column": exc.colno}
    except (TypeError, ValueError, UnicodeError, RecursionError):
        return {"kind": "not_parseable"}
    if duplicadas:
        return {"kind": "duplicate_keys", "keys": sorted(duplicadas)}
    if not isinstance(parsed, dict):
        return {"kind": "not_object"}
    try:
        size = len(raw.encode("utf-8"))
    except UnicodeError:
        size = None
    return {"kind": "strict_validation", "size_bytes": size,
            "top_level_keys": sorted(parsed.keys())}


def main(argv: list[str] | None = None) -> int:
    """Valida por padrão; --run libera um único job aprovado e sem escrita no ERP."""
    parser = argparse.ArgumentParser(description="Sincronização GestãoClick somente leitura e em lotes.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="Validar configuração sem rede nem reserva de lote.")
    mode.add_argument("--run", action="store_true", help="Executar uma janela autorizada pelo Master.")
    args = parser.parse_args(argv)
    stage = "load_secret"
    try:
        raw = os.environ.get("SYNC_JOB_CONFIG_JSON", "")
        if not raw.strip():
            print(json.dumps({"status": "invalid_configuration", "error_code": "SYNC_JOB_CONFIG_MISSING"}))
            return 2
        stage = "parse_secret"
        values = parse_json_seguro(raw)
        stage = "validate_configuration"
        configuration = validar_configuracao(values)
        if not args.run:
            result = {"status": "configuration_valid", "network_accessed": False}
        else:
            result = executar_sincronizacao(SupabaseAPI(configuration.settings), configuration)
        print(json.dumps(result, ensure_ascii=False))
        return 1 if result["status"] == "failed" else 0
    except Exception as exc:
        # Diagnóstico operacional seguro: nunca imprime valores do Secret,
        # mensagem da exceção ou repr de objetos da origem.
        diagnostic = (_diagnostico_json_seguro(raw)
                      if stage == "parse_secret" and isinstance(raw, str) else None)
        print(json.dumps({
            "status": "invalid_configuration",
            "error_code": "SYNC_CONFIGURATION_INVALID",
            "stage": stage,
            "error_type": type(exc).__name__,
            "diagnostic": diagnostic,
        }))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
