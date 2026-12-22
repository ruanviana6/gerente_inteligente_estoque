begin;

-- A lógica privilegiada permanece no schema privado. A função pública é
-- SECURITY INVOKER e apenas encaminha a chamada autenticada para o núcleo.
create or replace function private.expedicao_fila(
  p_offset integer,
  p_atrasados boolean default false
) returns jsonb
language plpgsql
stable
security definer
set search_path=''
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
      coalesce(sum(
        case
          when (v.payload->>'quantity') ~ '^-?[0-9]+(\\.[0-9]+)?$'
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
  )
  select coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb)
    into resultado
    from (
      select
        p.source_id,
        p.loja,
        p.pedido,
        p.data_pedido,
        private.expedicao_limite(p.data_pedido) as prazo_data,
        e.separado_em,
        j.observacao,
        (now() at time zone 'America/Fortaleza')::date >= private.expedicao_limite(private.expedicao_limite(p.data_pedido)) as atrasado,
        coalesce(r.itens_qtd, 0) as itens_qtd,
        coalesce(r.skus_qtd, 0) as skus_qtd,
        r.cliente,
        r.destino
      from private.pedidos_separacao p
      left join private.expedicoes e
        using (organization_id, source_id, loja, pedido)
      left join private.expedicao_observacoes j
        using (organization_id, source_id, loja, pedido)
      left join resumo_itens r
        using (organization_id, source_id, loja, pedido)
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

create or replace function public.expedicao_fila(
  p_offset integer,
  p_atrasados boolean default false
) returns jsonb
language sql
stable
security invoker
set search_path=''
as $$
  select private.expedicao_fila(p_offset,p_atrasados);
$$;

revoke all on function public.expedicao_fila(integer,boolean)
  from public,anon,service_role;
grant execute on function public.expedicao_fila(integer,boolean)
  to authenticated;

notify pgrst,'reload schema';
commit;
