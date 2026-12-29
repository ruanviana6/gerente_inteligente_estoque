"""Testes unitários da lógica de cadastro e filtro de Transportadoras."""

import sys
import types

import pytest

# Permite importar a lógica pura mesmo sem Streamlit instalado no ambiente de teste.
if "streamlit" not in sys.modules:
    sys.modules["streamlit"] = types.ModuleType("streamlit")

from web.transportadoras import (  # noqa: E402
    carregar_transportadoras,
    filtrar_transportadoras,
    gerar_csv_transportadoras,
    normalizar_texto,
    salvar_transportadoras,
    separar_itens,
    validar_transportadora,
)


def _exemplo_lista():
    return [
        validar_transportadora(
            "Expresso Ceará Sul",
            ["CE", "PE"],
            "Juazeiro do Norte, Crato, Barbalha, Petrolina",
            "Seg, Qua e Sex · 08h às 16h",
            "Ter, Qui e Sáb",
            "Rua José Avelino, 412 · Box 18 · Fortaleza/CE",
            "(85) 99814-2201",
        ),
        validar_transportadora(
            "Excursão São Luís Express",
            ["MA"],
            "São Luís, Imperatriz, Caxias",
            "Seg e Qui · 09h às 15h",
            "Qua e Sáb",
            "Rua Sobral, 120 · Box 03 · Fortaleza/CE",
        ),
    ]


def test_normalizar_e_separar_itens():
    assert normalizar_texto("  São   Luís  ") == "sao luis"
    assert separar_itens("Crato, crato; Juazeiro do Norte , ") == ["Crato", "Juazeiro do Norte"]


def test_validar_transportadora_exige_campos_minimos():
    with pytest.raises(ValueError):
        validar_transportadora("", ["CE"], "Sobral", "", "", "")
    with pytest.raises(ValueError):
        validar_transportadora("Teste", [], "Sobral", "", "", "")
    with pytest.raises(ValueError):
        validar_transportadora("Teste", ["CE"], "", "", "", "")


def test_filtrar_por_estado_cidade_sem_acento_e_nome():
    lista = _exemplo_lista()
    assert len(filtrar_transportadoras(lista, uf="CE")) == 1
    assert filtrar_transportadoras(lista, cidade="sao luis")[0]["nome"] == "Excursão São Luís Express"
    assert filtrar_transportadoras(lista, cidade="juazeiro")[0]["nome"] == "Expresso Ceará Sul"
    assert filtrar_transportadoras(lista, uf="MA", cidade="juazeiro") == []
    assert len(filtrar_transportadoras(lista, nome="express")) == 2


def test_salvar_carregar_e_exportar_csv(tmp_path):
    arquivo = tmp_path / "transportadoras.json"
    lista = _exemplo_lista()
    assert salvar_transportadoras(lista, arquivo) is True
    lida = carregar_transportadoras(arquivo)
    assert len(lida) == 2
    assert lida[0]["estados"] == ["CE", "PE"]
    csv_bytes = gerar_csv_transportadoras(lida)
    conteudo = csv_bytes.decode("utf-8-sig")
    assert "Expresso Ceará Sul" in conteudo
    assert "Juazeiro do Norte" in conteudo
