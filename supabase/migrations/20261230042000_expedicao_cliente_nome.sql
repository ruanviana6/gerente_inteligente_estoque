-- Permite armazenar o nome/razão social do cliente (customer_name) nas linhas de
-- venda sincronizadas para exibição e agrupamento na Expedição (shipping.manage),
-- sem expor esse campo na projeção analítica (private.sales_payload).

create or replace function private.validate_sales_line(
  p_row jsonb,
  p_source_id uuid,
  p_store_id text,
  p_start date,
  p_end date
) returns jsonb
language plpgsql
stable
set search_path = ''
as $$
declare
  k text;
  q numeric;
  ret numeric;
  d date;
begin
  if jsonb_typeof(p_row) is distinct from 'object' or exists (
    select 1
      from jsonb_object_keys(p_row) x
     where x not in (
       'source_id', 'store_id', 'document_id', 'document_code', 'customer_name', 'line_id',
       'product_id', 'sku', 'product_name', 'category', 'supplier',
       'sale_date', 'status', 'quantity', 'returned_quantity', 'source_updated_at'
     )
  ) then
    raise exception 'Campos de venda inválidos.' using errcode = '22023';
  end if;
  foreach k in array array['source_id', 'store_id', 'document_id', 'line_id', 'product_id', 'sku', 'sale_date', 'status'] loop
    if jsonb_typeof(p_row->k) is distinct from 'string' or length(btrim(p_row->>k)) not between 1 and 120 then
      raise exception 'Identificador ou data inválida.' using errcode = '22023';
    end if;
  end loop;
  if p_row ? 'document_code' and p_row->'document_code' <> 'null'::jsonb then
    if jsonb_typeof(p_row->'document_code') is distinct from 'string'
      or length(btrim(p_row->>'document_code')) not between 1 and 60
      or (p_row->>'document_code') ~ '[<>[:cntrl:]]' then
      raise exception 'Código comercial do pedido inválido.' using errcode = '22023';
    end if;
  end if;
  if p_row ? 'customer_name' and p_row->'customer_name' <> 'null'::jsonb then
    if jsonb_typeof(p_row->'customer_name') is distinct from 'string'
      or length(btrim(p_row->>'customer_name')) not between 1 and 200
      or (p_row->>'customer_name') ~ '[<>[:cntrl:]]' then
      raise exception 'Nome do cliente inválido.' using errcode = '22023';
    end if;
  end if;
  if p_row->>'source_id' <> p_source_id::text
    or p_row->>'store_id' <> p_store_id
    or p_row->>'sale_date' !~ '^\d{4}-\d{2}-\d{2}$'
    or p_row->>'status' not in ('potential', 'separating', 'completed', 'cancelled', 'returned', 'unknown') then
    raise exception 'Escopo ou status da venda inválido.' using errcode = '22023';
  end if;
  d := (p_row->>'sale_date')::date;
  if d < p_start or d > p_end then
    raise exception 'Venda fora do período.' using errcode = '22023';
  end if;
  foreach k in array array['product_name', 'category', 'supplier'] loop
    if p_row ? k and (jsonb_typeof(p_row->k) is distinct from 'string' or length(p_row->>k) > 300) then
      raise exception 'Descrição de produto inválida.' using errcode = '22023';
    end if;
  end loop;
  foreach k in array array['quantity', 'returned_quantity'] loop
    if jsonb_typeof(p_row->k) is distinct from 'number'
      or p_row->>k !~ '^[0-9]+(\.[0-9]{1,6})?$'
      or (p_row->>k)::numeric > 1e9 then
      raise exception 'Quantidade inválida.' using errcode = '22023';
    end if;
  end loop;
  q := (p_row->>'quantity')::numeric;
  ret := (p_row->>'returned_quantity')::numeric;
  if ret > q then
    raise exception 'Devolução maior que a quantidade.' using errcode = '22023';
  end if;
  if p_row ? 'source_updated_at' and p_row->'source_updated_at' <> 'null'::jsonb then
    if jsonb_typeof(p_row->'source_updated_at') <> 'string'
      or length(p_row->>'source_updated_at') > 40
      or p_row->>'source_updated_at' !~ '^\d{4}-\d{2}-\d{2}T.*(Z|[+-]\d{2}:\d{2})$'
      or (p_row->>'source_updated_at')::timestamptz > now() + interval '5 minutes' then
      raise exception 'Instante da alteração inválido.' using errcode = '22023';
    end if;
  end if;
  return p_row;
end $$;

-- Mantém a camada analítica (trends.view) sem customer_name.
create or replace function private.sales_payload(
  p_source_id uuid,
  p_store_id text,
  p_start date,
  p_end date
) returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  org uuid := private.require_permission('trends.view');
  rows jsonb;
  coverage jsonb;
begin
  if p_start is null or p_end is null or p_start > p_end or p_end - p_start > 3653 then
    raise exception 'Período de análise inválido.' using errcode = '22023';
  end if;
  if not exists (
    select 1 from public.integration_sources
     where id = p_source_id and organization_id = org and active and p_store_id = any(stores)
  ) then
    raise exception 'Fonte ou loja não autorizada.' using errcode = '42501';
  end if;
  if (
    select count(*)
      from public.sales_lines_current c
      join public.sales_line_versions v on v.id = c.version_id
     where c.organization_id = org and c.source_id = p_source_id and c.store_id = p_store_id
       and (v.payload->>'sale_date')::date between p_start and p_end
  ) > 20000 then
    raise exception 'Reduza o período para até vinte mil linhas.' using errcode = '54000';
  end if;
  select coalesce(
           jsonb_agg(v.payload - 'customer_name' order by v.payload->>'sale_date', c.document_id, c.line_id),
           '[]'::jsonb
         )
    into rows
    from public.sales_lines_current c
    join public.sales_line_versions v on v.id = c.version_id
   where c.organization_id = org and c.source_id = p_source_id and c.store_id = p_store_id
     and (v.payload->>'sale_date')::date between p_start and p_end;

  with observed as (
    select period_start, period_end, finished_at, id,
      max(period_end) over(order by period_start, period_end, id rows between unbounded preceding and 1 preceding) previous_end
    from public.sync_runs
    where organization_id = org and source_id = p_source_id and store_id = p_store_id
      and status = 'completed' and coverage_confirmed
  ), boundaries as (
    select *, case when previous_end is null or period_start > previous_end + 1 then 1 else 0 end new_island from observed
  ), grouped as (
    select *, sum(new_island) over(order by period_start, period_end, id rows unbounded preceding) island from boundaries
  ), islands as (
    select min(period_start) coverage_start, max(period_end) coverage_end, max(finished_at) last_sync, count(*) runs
    from grouped group by island
  )
  select jsonb_build_object(
    'coverage_start', coverage_start, 'coverage_end', coverage_end,
    'coverage_verified', coverage_start <= p_start, 'period_end_coverage_verified', true,
    'last_sync', last_sync, 'coverage_runs', runs
  ) into coverage
    from islands
   where coverage_start <= p_end and coverage_end >= p_end
   order by last_sync desc limit 1;

  return jsonb_build_object(
    'rows', rows,
    'metadata', coalesce(coverage, jsonb_build_object('coverage_verified', false)),
    'source_id', p_source_id,
    'store_id', p_store_id
  );
end $$;

-- Histórico de expedição também inclui o nome do cliente.
create or replace function private.expedicao_listar(
  p_historico boolean,
  p_offset integer default 0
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
  if p_historico then
    with codigos as (
      select
        c.organization_id,
        c.source_id,
        c.store_id as loja,
        c.document_id as pedido,
        max(nullif(btrim(coalesce(v.payload->>'document_code', '')), '')) as pedido_codigo,
        max(nullif(btrim(coalesce(v.payload->>'customer_name', '')), '')) as cliente
      from public.sales_lines_current c
      join public.sales_line_versions v
        on v.organization_id = c.organization_id
       and v.id = c.version_id
      where c.organization_id = org
      group by c.organization_id, c.source_id, c.store_id, c.document_id
    )
    select coalesce(jsonb_agg(to_jsonb(t)), '[]') into resultado from (
      select
        e.loja,
        e.pedido,
        coalesce(cd.pedido_codigo, e.pedido) as pedido_codigo,
        cd.cliente,
        e.despachado_em,
        u.display_name as responsavel,
        e.envio,
        e.detalhe,
        e.observacao
      from private.expedicoes e
      left join public.app_users u
        on u.user_id = e.despachado_por and u.organization_id = org
      left join codigos cd
        on cd.organization_id = e.organization_id
       and cd.source_id = e.source_id
       and cd.loja = e.loja
       and cd.pedido = e.pedido
      where e.organization_id = org and e.despachado_em is not null
      order by e.despachado_em desc, e.source_id, e.loja, e.pedido
      limit 50 offset p_offset
    ) t;
  else
    select coalesce(jsonb_agg(to_jsonb(t)), '[]') into resultado from (
      select
        p.source_id,
        p.loja,
        p.pedido,
        p.data_pedido,
        e.separado_em,
        (now() at time zone 'America/Fortaleza')::date >= private.expedicao_limite(private.expedicao_limite(p.data_pedido)) as atrasado
      from private.pedidos_separacao p
      left join private.expedicoes e
        using (organization_id, source_id, loja, pedido)
      where p.organization_id = org and e.despachado_em is null
      order by p.data_pedido, p.source_id, p.loja, p.pedido
      limit 50 offset p_offset
    ) t;
  end if;
  return resultado;
end $$;

notify pgrst, 'reload schema';
