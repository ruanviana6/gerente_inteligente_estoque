"""Monta a leitura GestãoClick a partir de configuração protegida do servidor.

Não há rotas ou métodos recebidos da interface. A tela escolhe somente um
período civil; contrato, campos, situações e filtros vêm dos Secrets revisados.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from integracoes.catalog_preview import _projetar
from integracoes.gestaoclick import (
    ContratoGestaoClick,
    ContratoInvalido,
    GestaoClickClient,
    GestaoClickConfig,
    MapaDocumentoGestaoClick,
    MapaLinhaGestaoClick,
    MapaVendasNativasGestaoClick,
    TransporteConsulta,
    normalizar_documentos,
    normalizar_linhas,
    normalizar_vendas_nativas,
    parse_json_seguro,
)
from sincronizacao.periodos import validar_periodo

_REQUIRED_FIELDS = frozenset({
    "document_id", "line_id", "product_id", "sku", "sale_date", "status", "quantity",
    "returned_quantity", "store_id",
})
_OPTIONAL_FIELDS = frozenset({"product_name", "category", "supplier", "source_updated_at"})
_STATUS = frozenset({"potential", "separating", "completed", "cancelled", "returned", "unknown"})
_FORBIDDEN_FILTERS = frozenset({"pagina", "limite", "usuario_id", "loja_id"})


def _json(values: Mapping[str, Any], name: str, *, optional: bool = False) -> dict:
    """Lê apenas objetos JSON limitados, com mensagens que não exibem seu conteúdo."""
    raw = values.get(name, "{}" if optional else None)
    if not isinstance(raw, str):
        raise ContratoInvalido(f"Configure {name} como JSON protegido do servidor.")
    try:
        return parse_json_seguro(raw)
    except ContratoInvalido:
        raise ContratoInvalido(f"O JSON protegido {name} é inválido.") from None


def _path(value: Any) -> tuple[str, ...]:
    """Converte um caminho declarativo, recusando expressões e percursos profundos."""
    if (not isinstance(value, list) or not 1 <= len(value) <= 6 or
            any(not isinstance(part, str) or not 1 <= len(part) <= 120 or
                any(ord(char) < 32 for char in part) for part in value)):
        raise ContratoInvalido("O mapa de campos deve conter caminhos em listas de texto.")
    return tuple(value)


def _fields(value: Any) -> dict[str, tuple[str, ...]]:
    """Admite somente colunas analíticas e impede inclusão de dados pessoais arbitrários."""
    if not isinstance(value, dict) or set(value) - (_REQUIRED_FIELDS | _OPTIONAL_FIELDS):
        raise ContratoInvalido("Campo fora da allowlist de análise de vendas.")
    return {key: _path(path) for key, path in value.items()}


@dataclass(frozen=True, repr=False)
class GestaoClickReader:
    """Lê um período autorizado, validando cobertura antes de entregar linhas ao sync."""

    config: GestaoClickConfig
    _contrato: ContratoGestaoClick
    _mapa: MapaDocumentoGestaoClick | MapaLinhaGestaoClick | MapaVendasNativasGestaoClick
    _period_filters: Mapping[str, str]
    _fixed_filters: Mapping[str, str]
    _transport: TransporteConsulta | None = None

    def new_client(self) -> GestaoClickClient:
        """Cria cliente compartilhável para aplicar o mesmo orçamento de chamadas."""
        return GestaoClickClient(self.config, self._contrato, self._transport)

    def read_catalog(self, client: GestaoClickClient | None = None) -> dict:
        """Lê o catálogo completo da loja no grão de produto-pai.

        O saldo raiz é agregado entre as variações; não atribui saldo a uma
        variação sem identidade confirmada.
        """
        endpoint = self._contrato.recursos.get("produtos")
        if endpoint is None:
            raise ContratoInvalido("O contrato aprovado não inclui GET /produtos.")
        if "loja_id" not in endpoint.filtros:
            raise ContratoInvalido("O GET /produtos não documenta o filtro obrigatório de loja.")
        consulta = client or self.new_client()
        response = consulta.consultar("produtos", {})
        rows = []
        product_ids = set()
        codes = set()
        total_stock = 0
        missing_ids = 0
        missing_codes = 0
        for raw in response.registros:
            projected, _, _ = _projetar(
                {"code": 200, "status": "success", "data": [raw]},
                max_exibidos=1,
            )
            if len(projected) != 1:
                raise ContratoInvalido("O catálogo não retornou um produto completo.")
            product = projected[0]
            if product.id in product_ids:
                raise ContratoInvalido("O catálogo repetiu um product_id entre páginas.")
            product_ids.add(product.id)
            if product.estoque is None or product.nome is None:
                raise ContratoInvalido("Produto sem nome ou saldo agregado; fotografia não atualizada.")
            if product.codigo_interno is not None:
                if product.codigo_interno in codes:
                    raise ContratoInvalido("Código interno repetido no catálogo; integração operacional bloqueada.")
                codes.add(product.codigo_interno)
            variation_ids = sum(1 for variation in product.variacoes if variation.id is None)
            variation_codes = sum(1 for variation in product.variacoes if variation.codigo is None)
            missing_ids += variation_ids
            missing_codes += variation_codes
            total_stock += product.estoque
            rows.append({
                "id": product.id,
                "codigo_interno": product.codigo_interno,
                "nome": product.nome,
                "categoria": product.categoria,
                "estoque": format(product.estoque, "f"),
                "variacoes_sem_id": variation_ids,
                "variacoes_sem_codigo": variation_codes,
            })
        if not rows:
            raise ContratoInvalido("O catálogo completo retornou zero produtos.")
        return {
            "rows": rows,
            "product_count": len(rows),
            "total_stock": format(total_stock, "f"),
            "missing_variation_ids": missing_ids,
            "missing_variation_codes": missing_codes,
            "pages": response.paginas,
            "coverage_confirmed": True,
        }

    def read(self, start: date | str, end: date | str, client: GestaoClickClient | None = None) -> list[dict]:
        """Consulta vendas GET e normaliza o resultado completo, sem gravar no banco.

        A comparação de cada data impede aceitar um filtro temporal ignorado
        silenciosamente pela origem. A contagem ainda requer reconciliação com
        a conta/loja autorizada; uma lista vazia não demonstra sua abrangência.
        """
        try:
            first, last = validar_periodo(start, end)
        except ValueError as erro:
            raise ContratoInvalido(str(erro)) from None
        if self._fixed_filters.get("tipo") == "vendas_balcao":
            raise ContratoInvalido("PDV/vendas de balcão está desativado para a sincronização da empresa.")
        filters = {**self._fixed_filters,
                   self._period_filters["start"]: first.isoformat(),
                   self._period_filters["end"]: last.isoformat()}
        consulta = client or GestaoClickClient(self.config, self._contrato, self._transport)
        response = consulta.consultar("vendas", filters)
        if isinstance(self._mapa, MapaVendasNativasGestaoClick):
            normalizer = normalizar_vendas_nativas
        elif isinstance(self._mapa, MapaDocumentoGestaoClick):
            normalizer = normalizar_documentos
        else:
            normalizer = normalizar_linhas
        rows = normalizer(response.registros, self._mapa, self.config.source_id, self.config.store_id)
        if any(not first.isoformat() <= row["sale_date"] <= last.isoformat() for row in rows):
            raise ContratoInvalido("A origem retornou vendas fora do período; confira os filtros no contrato.")
        return rows


def build_reader(
    values: Mapping[str, Any], transport: TransporteConsulta | None = None,
) -> GestaoClickReader:
    """Valida Secrets e monta leitor fechado, sem qualquer requisição de rede.

    O OpenAPI ou contrato declarativo, os mapas de campos/status e os nomes de
    filtros precisam ser conferidos pelo administrador. Nenhum vem da navegação
    ou de uploads da aplicação. A primeira leitura continua exigindo Master e
    autorização explícita no coordenador de sincronização.
    """
    if not isinstance(values, Mapping):
        raise ContratoInvalido("Configuração protegida do servidor inválida.")
    config = GestaoClickConfig.from_mapping(values)
    config.validar()
    contract_names = {"GESTAOCLICK_OPENAPI_JSON", "GESTAOCLICK_READ_CONTRACT_JSON"}
    configured_contracts = contract_names & values.keys()
    if len(configured_contracts) != 1:
        raise ContratoInvalido("Configure exatamente um contrato: OpenAPI ou contrato de leitura JSON.")
    contract_name = configured_contracts.pop()
    spec = _json(values, contract_name)
    builder = (ContratoGestaoClick.from_openapi if contract_name == "GESTAOCLICK_OPENAPI_JSON"
               else ContratoGestaoClick.from_read_contract)
    try:
        contrato = builder(spec, config.base_url, ("vendas", "produtos"))
    except ContratoInvalido:
        # Contratos legados continuam sincronizando vendas; catálogo só é
        # ativado quando o administrador incluiu explicitamente o recurso.
        contrato = builder(spec, config.base_url, ("vendas",))
    field_map = _json(values, "GESTAOCLICK_FIELD_MAP_JSON")
    statuses = _json(values, "GESTAOCLICK_STATUS_MAP_JSON")
    if (not statuses or any(not isinstance(value, str) for value in statuses.values()) or
            set(statuses.values()) - _STATUS or
            any(not isinstance(key, str) or not 1 <= len(key) <= 120 for key in statuses)):
        raise ContratoInvalido("O mapa de status da conta é inválido.")
    mode = field_map.get("mode")
    if mode == "documents":
        if set(field_map) != {"mode", "lines_path", "document_fields", "line_fields"}:
            raise ContratoInvalido("Mapa de documentos incompleto ou com opção não permitida.")
        document_fields = _fields(field_map["document_fields"])
        line_fields = _fields(field_map["line_fields"])
        if document_fields.keys() & line_fields.keys():
            raise ContratoInvalido("Campos de documento e linha não podem se sobrepor.")
        keys = document_fields.keys() | line_fields.keys()
        mapa: MapaDocumentoGestaoClick | MapaLinhaGestaoClick = MapaDocumentoGestaoClick(
            _path(field_map["lines_path"]), document_fields, line_fields, statuses,
        )
    elif mode == "lines":
        if set(field_map) != {"mode", "fields"}:
            raise ContratoInvalido("Mapa de linhas incompleto ou com opção não permitida.")
        fields = _fields(field_map["fields"])
        keys = fields.keys()
        mapa = MapaLinhaGestaoClick(fields, statuses)
    elif mode == "native_vendas":
        if set(field_map) != {"mode"}:
            raise ContratoInvalido("Mapa native_vendas não aceita chaves adicionais.")
        keys = _REQUIRED_FIELDS
        mapa = MapaVendasNativasGestaoClick(statuses)
    else:
        raise ContratoInvalido("O mapa de campos deve definir mode documents, lines ou native_vendas.")
    if not _REQUIRED_FIELDS.issubset(keys):
        raise ContratoInvalido("O mapa não contém todos os campos obrigatórios da análise.")
    period = _json(values, "GESTAOCLICK_PERIOD_FILTERS_JSON")
    endpoint_filters = contrato.recursos["vendas"].filtros
    if (set(period) != {"start", "end"} or
            any(not isinstance(value, str) for value in period.values()) or
            len(set(period.values())) != 2 or set(period.values()) - endpoint_filters or
            set(period.values()) & _FORBIDDEN_FILTERS):
        raise ContratoInvalido("Filtros temporais não confirmados no GET do contrato.")
    fixed = _json(values, "GESTAOCLICK_FIXED_FILTERS_JSON", optional=True)
    if fixed.get("tipo") == "vendas_balcao":
        raise ContratoInvalido("PDV/vendas de balcão está desativado para a sincronização da empresa.")
    if (set(fixed) - endpoint_filters or set(fixed) & (_FORBIDDEN_FILTERS | set(period.values())) or
            any(not isinstance(value, str) or not value or len(value) > 512 or
                any(ord(char) < 32 for char in value) for value in fixed.values())):
        raise ContratoInvalido("Filtros fixos não autorizados pelo contrato da conta.")
    return GestaoClickReader(config, contrato, mapa, period, fixed, transport)
