begin;

-- 1. Limpa linhas órfãs de sync_staging deixadas por execuções interrompidas/canceladas antigas.
delete from public.sync_staging s
using public.sync_runs r
where r.id = s.run_id
  and r.organization_id = s.organization_id
  and (
    r.status = 'cancelled'
    or (r.status = 'interrupted' and r.lease_until < now() - interval '1 hour')
  );

update public.sync_runs
   set status = 'cancelled',
       finished_at = coalesce(finished_at, now())
 where status = 'interrupted'
   and lease_until < now() - interval '1 hour';

-- 2. Permite o campo opcional document_code (código comercial do pedido no ERP)
-- preservando document_id como chave técnica de deduplicação.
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
       'source_id', 'store_id', 'document_id', 'document_code', 'line_id',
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

-- 3. No início de cada janela automática (begin), descarta sync_staging órfão
-- de execuções anteriores interrompidas/canceladas da mesma loja para não travar
-- a cota de 20.000 linhas em public.sync_staging.
create or replace function private.sync_job_step(
  p_secret text,
  p_claim uuid,
  p_action text,
  p_payload jsonb
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  a private.sync_automations;
  result jsonb;
  r public.sync_runs;
  permitted text[];
  error_code text;
begin
  if p_claim is null or p_action is null
    or p_action not in ('authorize', 'begin', 'stage', 'preview', 'commit', 'cancel', 'finish', 'fail')
    or jsonb_typeof(p_payload) is distinct from 'object'
    or octet_length(p_payload::text) > 1100000 then
    raise exception 'Etapa do agendador inválida.' using errcode = '22023';
  end if;
  a := private.sync_job_authorize(p_secret, p_claim);
  permitted := case p_action
    when 'authorize' then array['p_source_id', 'p_store_id']
    when 'begin' then array['p_source_id', 'p_store_id', 'p_request_key', 'p_period_start', 'p_period_end', 'p_expected_rows', 'p_expected_quantity', 'p_content_hash']
    when 'stage' then array['p_run_id', 'p_claim_token', 'p_page', 'p_rows']
    when 'preview' then array['p_run_id', 'p_claim_token']
    when 'commit' then array['p_run_id', 'p_claim_token', 'p_coverage_confirmed']
    when 'cancel' then array['p_run_id', 'p_claim_token']
    when 'fail' then array['error_code']
    else array[]::text[]
  end;
  if exists (select 1 from jsonb_object_keys(p_payload) k where not k = any(permitted)) then
    raise exception 'Parâmetro fora do contrato do agendador.' using errcode = '22023';
  end if;
  if p_action in ('authorize', 'begin') and (
    (p_payload->>'p_source_id') is distinct from a.source_id::text
    or (p_payload->>'p_store_id') is distinct from a.store_id
  ) then
    raise exception 'Escopo do agendador divergente.' using errcode = '42501';
  end if;
  if p_action in ('stage', 'preview', 'commit', 'cancel') and (
    a.run_id is null
    or (p_payload->>'p_run_id') is distinct from a.run_id::text
    or (p_payload->>'p_claim_token') is distinct from a.run_claim_token::text
  ) then
    raise exception 'Execução não pertence à concessão.' using errcode = '42501';
  end if;

  case p_action
  when 'authorize' then
    result := jsonb_build_object(
      'allowed', true,
      'organization_id', a.organization_id,
      'actor_id', a.approved_by,
      'source_id', a.source_id,
      'store_id', a.store_id,
      'contract_hash', a.contract_hash
    );
  when 'begin' then
    if (p_payload->>'p_request_key') is distinct from a.request_key::text
      or (p_payload->>'p_period_start') is distinct from a.job_start::text
      or (p_payload->>'p_period_end') is distinct from a.job_end::text then
      raise exception 'Janela ou repetição divergente da concessão.' using errcode = '42501';
    end if;
    -- Libera staging de execuções antigas abandonadas desta fonte/loja que não pertencem a esta concessão.
    delete from public.sync_staging s
     using public.sync_runs old_r
     where old_r.id = s.run_id
       and old_r.organization_id = a.organization_id
       and old_r.source_id = a.source_id
       and old_r.store_id = a.store_id
       and old_r.request_key is distinct from a.request_key
       and (
         old_r.status = 'cancelled'
         or (old_r.status = 'interrupted' and old_r.lease_until < now())
       );
    update public.sync_runs
       set status = 'cancelled',
           finished_at = coalesce(finished_at, now())
     where organization_id = a.organization_id
       and source_id = a.source_id
       and store_id = a.store_id
       and request_key is distinct from a.request_key
       and status = 'interrupted'
       and lease_until < now();
    result := private.sync_begin_core(
      a.organization_id, a.approved_by, a.source_id, a.store_id, a.request_key,
      a.job_start, a.job_end,
      (p_payload->>'p_expected_rows')::integer,
      (p_payload->>'p_expected_quantity')::numeric,
      p_payload->>'p_content_hash'
    );
    update private.sync_automations
       set run_id = (result->>'id')::uuid,
           run_claim_token = (result->>'claim_token')::uuid
     where id = a.id;
  when 'stage' then
    result := private.sync_stage_core(
      a.organization_id, a.approved_by, a.run_id, a.run_claim_token,
      (p_payload->>'p_page')::integer, p_payload->'p_rows'
    );
  when 'preview' then
    result := private.sync_preview_core(a.organization_id, a.approved_by, a.run_id, a.run_claim_token);
  when 'commit' then
    if p_payload->'p_coverage_confirmed' is distinct from 'false'::jsonb then
      raise exception 'Agendamento não declara conferência humana de abrangência.' using errcode = '22023';
    end if;
    result := private.sync_commit_core(a.organization_id, a.approved_by, a.run_id, a.run_claim_token, false);
  when 'cancel' then
    result := private.sync_cancel_core(a.organization_id, a.approved_by, a.run_id, a.run_claim_token);
    update private.sync_automations set run_id = null, run_claim_token = null, request_key = null where id = a.id;
  when 'finish' then
    select * into r
      from public.sync_runs
     where id = a.run_id and organization_id = a.organization_id
       and source_id = a.source_id and store_id = a.store_id
       and request_key = a.request_key and status = 'completed';
    if not found then
      raise exception 'Lote ainda não consolidado.' using errcode = '22023';
    end if;
    update private.sync_automations set
      cursor_end = case when a.job_kind = 'backfill' then case when a.job_start > a.history_start then a.job_start - 1 else null end else cursor_end end,
      rotation_end = case when a.job_kind = 'historical' then case when a.job_start > a.history_start then a.job_start - 1 else recent_through end else rotation_end end,
      recent_through = case when a.job_kind = 'recent' then greatest(recent_through, a.job_end) else recent_through end,
      recent_next = case when a.job_kind = 'recent' then a.job_end < (now() at time zone 'America/Fortaleza')::date when a.job_kind = 'historical' then true else recent_next end,
      next_due = now() + case
        when (a.job_kind = 'backfill' and a.job_start > a.history_start)
          or (a.job_kind = 'recent' and a.job_end < (now() at time zone 'America/Fortaleza')::date)
          then interval '60 minutes'
        else make_interval(hours => a.interval_hours)
      end,
      claim = null, lease_until = null, job_start = null, job_end = null, job_kind = null,
      request_key = null, run_id = null, run_claim_token = null,
      last_success = now(), last_error_code = null, updated_at = now()
     where id = a.id;
    insert into public.audit_events(organization_id, author_id, action, target, details)
    values (
      a.organization_id, a.approved_by, 'integrations.automation.finish', a.id::text,
      jsonb_build_object('run_id', r.id, 'rows', r.row_count, 'changed', r.changed_rows, 'coverage_confirmed', false)
    );
    return jsonb_build_object('status', 'completed', 'finished', true);
  when 'fail' then
    error_code := coalesce(p_payload->>'error_code', 'SYNC_FAILED');
    if error_code not in ('SYNC_FAILED', 'SOURCE_UNAVAILABLE', 'CONTRACT_INVALID', 'AUTHORIZATION_DENIED', 'BUDGET_EXCEEDED') then
      raise exception 'Código de falha não permitido.' using errcode = '22023';
    end if;
    select * into r from public.sync_runs where id = a.run_id and organization_id = a.organization_id;
    if found and r.status = 'completed' then
      update private.sync_automations
         set next_due = now() + interval '60 minutes', claim = null, lease_until = null,
             last_error_code = error_code, updated_at = now()
       where id = a.id;
    else
      perform private.sync_automation_stop(a);
      update private.sync_automations
         set next_due = now() + interval '60 minutes', claim = null, lease_until = null,
             run_id = null, run_claim_token = null, request_key = null,
             last_error_code = error_code, updated_at = now()
       where id = a.id;
    end if;
    return jsonb_build_object('failed', true);
  end case;
  update private.sync_automations set lease_until = now() + interval '15 minutes', updated_at = now() where id = a.id;
  return result;
end $$;

alter function public.sync_job_step(text, uuid, text, jsonb)
  set statement_timeout = '60s';
alter function private.sync_job_step(text, uuid, text, jsonb)
  set statement_timeout = '60s';

-- 4. Expedição expõe pedido_codigo (codigo comercial do GestãoClick) mantendo pedido (id interno) para deduplicação e RPCs.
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
        max(nullif(btrim(coalesce(v.payload->>'document_code', '')), '')) as pedido_codigo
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

-- 5. Regras de Reposição (embalagens e parâmetros) funcionam também com o catálogo
-- sincronizado no Supabase, sem exigir importação manual de CSV.
create or replace function private.sku_pertence_catalogo(p_org uuid, p_sku text)
returns boolean
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  existe_current boolean := false;
begin
  if p_sku is null or length(btrim(p_sku)) not between 1 and 120 then
    return false;
  end if;
  if exists (
    select 1
      from public.inventory_current c
      join public.inventory_products p
        on p.organization_id = c.organization_id and p.batch_id = c.batch_id
     where c.organization_id = p_org and p.codigo = p_sku
  ) then
    return true;
  end if;
  if exists (
    select 1
      from public.catalog_stock_batches b
      join public.catalog_stock_rows r
        on r.organization_id = b.organization_id and r.batch_id = b.id
     where b.organization_id = p_org
       and (r.codigo_interno = p_sku or r.product_id = p_sku)
  ) then
    return true;
  end if;
  if to_regclass('private.catalog_stock_current') is not null then
    execute 'select exists(select 1 from private.catalog_stock_current where organization_id = $1 and active and (codigo_interno = $2 or product_id = $2))'
      into existe_current
      using p_org, p_sku;
    if existe_current then
      return true;
    end if;
  end if;
  return false;
end $$;

revoke all on function private.sku_pertence_catalogo(uuid, text)
  from public, anon, authenticated, service_role;

create or replace function private.save_replenishment_packaging(
  p_sku text,
  p_effective date,
  p_units integer,
  p_minimum integer,
  p_multiple integer,
  p_maximum integer,
  p_note text,
  p_expected uuid
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  org uuid;
  previous public.replenishment_packaging_versions;
  new_id uuid;
begin
  org := private.require_permission('parameters.edit');
  if p_sku is null or length(btrim(p_sku)) not between 1 and 120 or p_effective is null
    or p_effective < '2000-01-01' or p_effective > current_date + 365 or p_units not between 1 and 100000
    or p_minimum < 0 or p_multiple < 1 or (p_maximum is not null and (p_maximum < 1 or p_maximum < p_minimum))
    or p_units is null or p_minimum is null or p_multiple is null or p_note is null or length(p_note) > 500 then
    raise exception 'Regra de embalagem inválida.' using errcode = '22023';
  end if;
  if not private.sku_pertence_catalogo(org, p_sku) then
    raise exception 'Produto não consta no catálogo atual.' using errcode = '22023';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('packaging:' || org::text || ':' || p_sku, 0));
  select * into previous
    from public.replenishment_packaging_versions
   where organization_id = org and sku = p_sku
   order by created_at desc, id desc
   limit 1;
  if previous.id is distinct from p_expected then
    raise exception 'A regra mudou; revise a prévia.' using errcode = '40001';
  end if;
  if previous.id is not null and previous.effective_on = p_effective and previous.units_per_box = p_units
      and previous.minimum_lot = p_minimum and previous.production_multiple = p_multiple
      and previous.maximum_units is not distinct from p_maximum and previous.note = p_note then
    return jsonb_build_object('id', previous.id, 'reused', true);
  end if;
  insert into public.replenishment_packaging_versions(
    organization_id, sku, effective_on, units_per_box,
    minimum_lot, production_multiple, maximum_units, note, author_id
  )
  values (org, p_sku, p_effective, p_units, p_minimum, p_multiple, p_maximum, p_note, auth.uid())
  returning id into new_id;
  insert into public.audit_events(organization_id, author_id, action, target)
  values (org, auth.uid(), 'replenishment.packaging', p_sku);
  return jsonb_build_object('id', new_id, 'reused', false);
end $$;

create or replace function private.update_parameters(p_codigo text, p_values jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  org uuid;
  field text;
  n numeric;
begin
  org := private.require_permission('parameters.edit');
  if jsonb_typeof(p_values) is distinct from 'object'
    or (select count(*) from jsonb_object_keys(p_values)) <> 3 then
    raise exception 'Parâmetros inválidos.' using errcode = '22023';
  end if;
  foreach field in array array['prazo_entrega_dias', 'estoque_seguranca', 'cobertura_alvo_dias'] loop
    if jsonb_typeof(p_values->field) is distinct from 'number' then
      raise exception 'Parâmetros inválidos.' using errcode = '22023';
    end if;
    n := (p_values->>field)::numeric;
    if n < 0 or n > 2147483647 or n <> trunc(n) or (field = 'cobertura_alvo_dias' and n = 0) then
      raise exception 'Parâmetros fora do limite.' using errcode = '22023';
    end if;
  end loop;
  if not private.sku_pertence_catalogo(org, p_codigo) then
    raise exception 'Produto não encontrado.' using errcode = '22023';
  end if;
  insert into public.product_parameters(organization_id, codigo, prazo_entrega_dias, estoque_seguranca, cobertura_alvo_dias)
  values (
    org, p_codigo,
    (p_values->>'prazo_entrega_dias')::numeric::integer,
    (p_values->>'estoque_seguranca')::numeric::integer,
    (p_values->>'cobertura_alvo_dias')::numeric::integer
  )
  on conflict (organization_id, codigo) do update set
    prazo_entrega_dias = excluded.prazo_entrega_dias,
    estoque_seguranca = excluded.estoque_seguranca,
    cobertura_alvo_dias = excluded.cobertura_alvo_dias,
    updated_at = now();
  insert into public.audit_events(organization_id, author_id, action, target, details)
  values (org, auth.uid(), 'parameters.edit', p_codigo, p_values);
  return jsonb_build_object('updated', true);
end $$;

-- 6. Pedidos que ainda podem sair: lê automaticamente das vendas sincronizadas no Supabase
-- quando o último sync concluído for mais recente do que a consulta manual salva.
create or replace function private.pedidos_abertos_ler(p_source_id uuid, p_store_id text)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  org uuid := private.sync_source(p_source_id, p_store_id);
  manual_row private.quadro_pedidos_abertos;
  last_run public.sync_runs;
  v_inicio date;
  v_fim date;
  v_produtos jsonb;
begin
  perform private.require_permission('inventory.view');
  select * into manual_row
    from private.quadro_pedidos_abertos
   where organization_id = org and source_id = p_source_id and store_id = p_store_id;

  select * into last_run
    from public.sync_runs
   where organization_id = org and source_id = p_source_id and store_id = p_store_id
     and status = 'completed' and finished_at is not null
   order by finished_at desc, id desc
   limit 1;

  if last_run.id is not null and (
    manual_row.consultado_em is null or last_run.finished_at > manual_row.consultado_em
  ) then
    v_fim := last_run.period_end;
    v_inicio := greatest(last_run.period_start, v_fim - 6);
    select coalesce(jsonb_agg(jsonb_build_object(
      'id', agg.product_id,
      'separacao', trim(trailing '.' from trim(trailing '0' from to_char(agg.sep_qtd, 'FM999999999999999990.999999'))),
      'andamento', trim(trailing '.' from trim(trailing '0' from to_char(agg.and_qtd, 'FM999999999999999990.999999')))
    ) order by agg.product_id), '[]'::jsonb)
      into v_produtos
      from (
        select
          v.payload->>'product_id' as product_id,
          coalesce(sum(case when v.payload->>'status' = 'separating'
            then greatest(0, (v.payload->>'quantity')::numeric - coalesce((v.payload->>'returned_quantity')::numeric, 0))
            else 0 end), 0) as sep_qtd,
          coalesce(sum(case when v.payload->>'status' = 'potential'
            then greatest(0, (v.payload->>'quantity')::numeric - coalesce((v.payload->>'returned_quantity')::numeric, 0))
            else 0 end), 0) as and_qtd
        from public.sales_lines_current c
        join public.sales_line_versions v
          on v.organization_id = c.organization_id and v.id = c.version_id
        where c.organization_id = org
          and c.source_id = p_source_id
          and c.store_id = p_store_id
          and v.payload->>'status' in ('separating', 'potential')
          and (v.payload->>'sale_date')::date between v_inicio and v_fim
        group by v.payload->>'product_id'
      ) agg
     where agg.sep_qtd > 0 or agg.and_qtd > 0;

    return jsonb_build_object(
      'inicio', v_inicio,
      'fim', v_fim,
      'consultado_em', last_run.finished_at,
      'produtos', v_produtos,
      'origem', 'sync_automatico'
    );
  end if;

  if manual_row.consultado_em is not null then
    return jsonb_build_object(
      'inicio', manual_row.inicio,
      'fim', manual_row.fim,
      'consultado_em', manual_row.consultado_em,
      'produtos', manual_row.produtos
    );
  end if;

  return '{}'::jsonb;
end $$;

notify pgrst, 'reload schema';
commit;
