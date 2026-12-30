-- Expõe em_separacao_em na fila de expedição: primeira observação do pedido
-- com status 'separating' (6548068) em public.sales_line_versions.

create or replace function private.expedicao_fila(
  p_offset integer,
  p_atrasados boolean default false
) returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  org uuid := private.require_permission('shipping.manage');
  resultado jsonb;
begin
  if p_offset is null or p_offset < 0 then
    raise exception 'Página inválida';
  end if;

  with resumo_itens as (
    select
      c.organization_id,
      c.source_id,
      c.store_id as loja,
      c.document_id as pedido,
      max(nullif(btrim(coalesce(v.payload->>'document_code', '')), '')) as pedido_codigo,
      coalesce(sum(
        case
          when (v.payload->>'quantity') ~ '^-?[0-9]+(\.[0-9]+)?$'
            then (v.payload->>'quantity')::numeric
          else 0
        end
      ), 0) as itens_qtd,
      count(distinct nullif(btrim(coalesce(v.payload->>'sku', v.payload->>'product_id', '')), '')) as skus_qtd,
      max(nullif(btrim(coalesce(
        v.payload->>'customer_name',
        v.payload->>'nome_cliente',
        v.payload->>'customer_ref',
        ''
      )), '')) as cliente,
      max(nullif(btrim(concat_ws(
        ' · ',
        nullif(btrim(coalesce(v.payload->>'city', v.payload->>'city_name', v.payload->>'cidade', '')), ''),
        nullif(btrim(coalesce(v.payload->>'state', v.payload->>'uf', '')), '')
      )), '')) as destino
    from public.sales_lines_current c
    join public.sales_line_versions v
      on v.organization_id = c.organization_id
     and v.id = c.version_id
    where c.organization_id = org
    group by c.organization_id, c.source_id, c.store_id, c.document_id
  ),
  inicio_separacao as (
    select
      v.organization_id,
      v.source_id,
      v.store_id as loja,
      v.document_id as pedido,
      min(v.observed_at) as em_separacao_em
    from public.sales_line_versions v
    where v.organization_id = org
      and v.payload->>'status' = 'separating'
    group by v.organization_id, v.source_id, v.store_id, v.document_id
  )
  select coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb)
    into resultado
    from (
      select
        p.source_id,
        p.loja,
        p.pedido,
        coalesce(r.pedido_codigo, p.pedido) as pedido_codigo,
        p.data_pedido,
        private.expedicao_limite(p.data_pedido) as prazo_data,
        s.em_separacao_em,
        e.separado_em,
        j.observacao,
        (now() at time zone 'America/Fortaleza')::date >= private.expedicao_limite(private.expedicao_limite(p.data_pedido)) as atrasado,
        coalesce(r.itens_qtd, 0) as itens_qtd,
        coalesce(r.skus_qtd, 0) as skus_qtd,
        r.cliente,
        r.destino
      from private.pedidos_separacao p
      left join private.expedicoes e
        on e.organization_id = p.organization_id
       and e.source_id = p.source_id
       and e.loja = p.loja
       and e.pedido = p.pedido
      left join private.expedicao_observacoes j
        on j.organization_id = p.organization_id
       and j.source_id = p.source_id
       and j.loja = p.loja
       and j.pedido = p.pedido
      left join resumo_itens r
        on r.organization_id = p.organization_id
       and r.source_id = p.source_id
       and r.loja = p.loja
       and r.pedido = p.pedido
      left join inicio_separacao s
        on s.organization_id = p.organization_id
       and s.source_id = p.source_id
       and s.loja = p.loja
       and s.pedido = p.pedido
      where p.organization_id = org
        and e.despachado_em is null
        and (
          not p_atrasados
          or (now() at time zone 'America/Fortaleza')::date >= private.expedicao_limite(private.expedicao_limite(p.data_pedido))
        )
      order by p.data_pedido, p.source_id, p.loja, p.pedido
      limit 50 offset p_offset
    ) t;

  return resultado;
end
$$;

notify pgrst, 'reload schema';
