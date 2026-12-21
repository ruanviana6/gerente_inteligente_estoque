"""Testa o adaptador nativo GET /vendas (mode=native_vendas) sem rede."""

import json
import os
from unittest.mock import patch

import pytest

from integracoes.configuration import contract_fingerprint
from integracoes.gestaoclick import ContratoInvalido, RespostaGestaoClick
from integracoes.runtime import build_reader
from scripts import run_sync
from sincronizacao.automatic import validar_configuracao
from web.settings import PROJECT_REF

BASE = "https://api.gestaoclick.com"
ORG_ID = "00000000-0000-4000-8000-000000000001"
SOURCE_ID = "00000000-0000-4000-8000-000000000002"
STORE_ID = "416023"
JOB_SECRET = "a" * 64


def native_secrets():
    """Retorna configuração fictícia completa usando mode=native_vendas."""
    return {
        "SUPABASE_URL": f"https://{PROJECT_REF}.supabase.co",
        "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_ficticia",
        "SYNC_JOB_SECRET": JOB_SECRET,
        "GESTAOCLICK_ENABLED": "true",
        "GESTAOCLICK_BASE_URL": BASE,
        "GESTAOCLICK_ACCESS_TOKEN": "token-ficticio",
        "GESTAOCLICK_SECRET_ACCESS_TOKEN": "segredo-ficticio",
        "GESTAOCLICK_ORGANIZATION_ID": ORG_ID,
        "GESTAOCLICK_SOURCE_ID": SOURCE_ID,
        "GESTAOCLICK_STORE_ID": STORE_ID,
        "GESTAOCLICK_PERIOD_FILTERS_JSON": '{"start":"data_inicio","end":"data_fim"}',
        "GESTAOCLICK_READ_CONTRACT_JSON": json.dumps({
            "version": 1,
            "base_url": BASE,
            "documentation_urls": ["https://api.gestaoclick.com/docs"],
            "resources": {
                "vendas": {
                    "method": "GET",
                    "filters": ["data_inicio", "data_fim", "loja_id", "pagina", "limite", "tipo"],
                }
            },
        }),
        "GESTAOCLICK_FIELD_MAP_JSON": '{"mode":"native_vendas"}',
        "GESTAOCLICK_STATUS_MAP_JSON": '{"6548068":"separating","6548069":"potential","6548070":"completed"}',
        "GESTAOCLICK_FIXED_FILTERS_JSON": '{"tipo":"produto"}',
    }


class TransporteNativoFicticio:
    """Devolve resposta no formato nativo real GET /vendas do GestãoClick."""

    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def get(self, url, headers, timeout):
        self.calls.append(url)
        payload = {
            "code": 200,
            "status": "success",
            "data": self.rows,
            "meta": {
                "pagina_atual": 1,
                "total_paginas": 1,
                "total_registros": len(self.rows),
                "proxima_url": None,
            },
        }
        return RespostaGestaoClick(200, json.dumps(payload).encode("utf-8"))


def sample_native_doc(**overrides):
    """Espelha a estrutura retornada por /vendas na prévia real."""
    doc = {
        "id": "421511339",
        "codigo": "20943",
        "data": "2026-12-19",
        "situacao_id": "6548070",
        "nome_cliente": "NÃO COLETAR",
        "produtos": [
            {"produto": {"produto_id": "92891999", "variacao_id": "0", "quantidade": "1.000", "sigla_unidade": "UN"}},
            {"produto": {"produto_id": "67454584", "variacao_id": "12", "quantidade": "2.500", "nome_produto": "Body Mist"}},
        ],
    }
    doc.update(overrides)
    return doc


def test_native_vendas_leitura_completa():
    transport = TransporteNativoFicticio([sample_native_doc()])
    reader = build_reader(native_secrets(), transport)
    assert transport.calls == []
    rows = reader.read("2026-12-14", "2026-12-20")
    assert len(rows) == 2
    assert rows[0]["document_id"] == "421511339"
    assert rows[0]["line_id"] == "421511339:92891999:0:1"
    assert rows[0]["sku"] == "92891999"
    assert rows[0]["status"] == "completed"
    assert rows[0]["quantity"] == 1.0
    assert rows[0]["returned_quantity"] == 0.0
    assert rows[0]["store_id"] == STORE_ID
    assert rows[0]["sigla_unidade"] == "UN"
    assert "nome_cliente" not in rows[0]

    assert rows[1]["line_id"] == "421511339:67454584:12:2"
    assert rows[1]["sku"] == "67454584-12"
    assert rows[1]["product_name"] == "Body Mist"
    assert rows[1]["quantity"] == 2.5
    assert "sigla_unidade" not in rows[1]


def test_native_vendas_rejeita_chaves_extras_no_mapa():
    values = native_secrets()
    values["GESTAOCLICK_FIELD_MAP_JSON"] = '{"mode":"native_vendas","extra":true}'
    with pytest.raises(ContratoInvalido):
        build_reader(values)


def test_native_vendas_rejeita_loja_divergente():
    transport = TransporteNativoFicticio([sample_native_doc(loja_id="999999")])
    reader = build_reader(native_secrets(), transport)
    with pytest.raises(ContratoInvalido):
        reader.read("2026-12-14", "2026-12-20")


def test_native_vendas_classifica_situacao_nao_mapeada_como_unknown():
    transport = TransporteNativoFicticio([sample_native_doc(situacao_id="1111111")])
    reader = build_reader(native_secrets(), transport)
    rows = reader.read("2026-12-14", "2026-12-20")
    assert all(row["status"] == "unknown" for row in rows)


def test_native_vendas_rejeita_data_fora_do_periodo():
    transport = TransporteNativoFicticio([sample_native_doc(data="2026-12-01")])
    reader = build_reader(native_secrets(), transport)
    with pytest.raises(ContratoInvalido):
        reader.read("2026-12-14", "2026-12-20")


def test_native_vendas_valida_configuracao_e_run_sync_check():
    values = native_secrets()
    fp = contract_fingerprint(values)
    assert len(fp) == 64
    cfg = validar_configuracao(values)
    assert cfg.contract_hash == fp
    with patch.dict(os.environ, {"SYNC_JOB_CONFIG_JSON": json.dumps(values)}, clear=False):
        assert run_sync.main(["--check"]) == 0


def test_native_vendas_preserva_unidade_nao_un_sem_converter_quantidade():
    transport = TransporteNativoFicticio([sample_native_doc(produtos=[
        {"produto": {"produto_id": "92891999", "variacao_id": "0", "quantidade": "1.500", "sigla_unidade": "KG"}}
    ])])
    reader = build_reader(native_secrets(), transport)
    row = reader.read("2026-12-14", "2026-12-20")[0]
    assert row["quantity"] == 1.5
    assert row["sigla_unidade"] == "KG"


def test_native_vendas_rejeita_unidade_com_controle():
    transport = TransporteNativoFicticio([sample_native_doc(produtos=[
        {"produto": {"produto_id": "92891999", "variacao_id": "0", "quantidade": "1", "sigla_unidade": "UN\n"}}
    ])])
    reader = build_reader(native_secrets(), transport)
    with pytest.raises(ContratoInvalido):
        reader.read("2026-12-14", "2026-12-20")
