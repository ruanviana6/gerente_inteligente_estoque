-- Estado atual do catálogo GestãoClick, separado das fotografias manuais limitadas.
-- A leitura agendada usa somente GET; este núcleo grava apenas a cópia no Supabase.
begin;

create table if not exists private.catalog_stock_current_state (
  id uuid primary key,
  organization_id uuid not null,
  source_id uuid not null,
  store_id text not null,
  snapshot_at timestamptz not null,
  product_count integer not null check (product_count between 1 and 10000),
  total_stock numeric(18,6) not null,
  missing_variation_ids integer not null default 0,
  missing_variation_codes integer not null default 0,
  mapping_valid boolean not null default false,
  stock_integral boolean not null default false,
  stock_nonnegative boolean not null default false,
  checksum text not null,
  updated_at timestamptz not null default now(),
  unique (organization_id, source_id, store_id)
);

create table if not exists private.catalog_stock_current (
  organization_id uuid not null,
  source_id uuid not null,
  store_id text not null,
  product_id text not null,
  codigo_interno text,
  nome text not null,
  categoria text,
  estoque numeric(18,6) not null,
  variacoes_sem_id integer not null default 0,
  variacoes_sem_codigo integer not null default 0,
  snapshot_id uuid not null,
  snapshot_at timestamptz not null,
  active boolean not null default true,
  updated_at timestamptz not null default now(),
  primary key (organization_id, source_id, store_id, product_id)
);

create index if not exists catalog_stock_current_active_idx
  on private.catalog_stock_current (organization_id, source_id, store_id, active);

revoke all on private.catalog_stock_current_state, private.catalog_stock_current
  from public, anon, authenticated, service_role;

create or replace function private.sync_catalog_current_core(
  p_organization_id uuid,
  p_actor_id uuid,
  p_source_id uuid,
  p_store_id text,
  p_snapshot_at timestamptz,
  p_expected_rows integer,
  p_expected_stock numeric,
  p_rows jsonb
) returns jsonb
language plpgsql security definer set search_path='' as $$
declare
  linha jsonb;
  product_id text;
  code text;
  product_name text;
  category_name text;
  stock_text text;
  missing_ids_text text;
  missing_codes_text text;
  row_count integer;
  total_stock numeric := 0;
  missing_ids integer := 0;
  missing_codes integer := 0;
  code_count integer;
  distinct_code_count integer;
  mapping_valid boolean;
  stock_integral boolean;
  stock_nonnegative boolean;
  fingerprint text;
  snapshot_id uuid := gen_random_uuid();
begin
  if p_organization_id is null or p_actor_id is null or p_source_id is null
     or p_store_id is null or length(btrim(p_store_id)) not between 1 and 120
     or p_snapshot_at is null or p_snapshot_at < now()-interval '15 minutes'
     or p_snapshot_at > now()+interval '5 minutes'
     or p_expected_rows is null or p_expected_rows not between 1 and 10000
     or p_expected_stock is null or abs(p_expected_stock)>1000000000000
     or jsonb_typeof(p_rows) is distinct from 'array'
     or jsonb_array_length(p_rows)<>p_expected_rows
     or pg_column_size(p_rows)>1048576 then
    raise exception 'Fotografia automática do catálogo incompleta.' using errcode='22023';
  end if;
  if not exists(select 1 from public.app_users u
      where u.user_id=p_actor_id and u.organization_id=p_organization_id and u.active) then
    raise exception 'Ator da sincronização inválido.' using errcode='42501';
  end if;

  row_count := jsonb_array_length(p_rows);
  for linha in select value from jsonb_array_elements(p_rows) loop
    if jsonb_typeof(linha) is distinct from 'object'
       or not (linha ?& array['id','codigo_interno','nome','categoria','estoque',
                              'variacoes_sem_id','variacoes_sem_codigo'])
       or exists(select 1 from jsonb_object_keys(linha) k
                 where k <> all(array['id','codigo_interno','nome','categoria','estoque',
                                      'variacoes_sem_id','variacoes_sem_codigo'])) then
      raise exception 'Campos do catálogo fora do contrato.' using errcode='22023';
    end if;
    product_id := linha->>'id';
    code := linha->>'codigo_interno';
    product_name := linha->>'nome';
    category_name := linha->>'categoria';
    stock_text := linha->>'estoque';
    missing_ids_text := linha->>'variacoes_sem_id';
    missing_codes_text := linha->>'variacoes_sem_codigo';
    if jsonb_typeof(linha->'id') is distinct from 'string'
       or product_id !~ '^[0-9]{1,30}$' or product_id::numeric<=0
       or jsonb_typeof(linha->'codigo_interno') not in ('null','string')
       or (code is not null and (length(btrim(code)) not between 1 and 100 or code ~ '[<>[:cntrl:]]'))
       or jsonb_typeof(linha->'nome') is distinct from 'string'
       or length(btrim(product_name)) not between 1 and 200 or product_name ~ '[<>[:cntrl:]]'
       or jsonb_typeof(linha->'categoria') not in ('null','string')
       or (category_name is not null and
           (length(btrim(category_name)) not between 1 and 200 or category_name ~ '[<>[:cntrl:]]'))
       or jsonb_typeof(linha->'estoque') is distinct from 'string'
       or stock_text !~ '^-?[0-9]{1,10}([.][0-9]{1,6})?$'
       or abs(stock_text::numeric)>1000000000
       or jsonb_typeof(linha->'variacoes_sem_id') is distinct from 'number'
       or missing_ids_text !~ '^[0-9]{1,3}$' or missing_ids_text::integer>100
       or jsonb_typeof(linha->'variacoes_sem_codigo') is distinct from 'number'
       or missing_codes_text !~ '^[0-9]{1,3}$' or missing_codes_text::integer>100 then
      raise exception 'Dados de produto ou saldo inválidos.' using errcode='22023';
    end if;
    total_stock := total_stock + stock_text::numeric;
    missing_ids := missing_ids + missing_ids_text::integer;
    missing_codes := missing_codes + missing_codes_text::integer;
  end loop;

  if (select count(distinct item->>'id') from jsonb_array_elements(p_rows) item)<>row_count
     or total_stock<>p_expected_stock then
    raise exception 'IDs ou soma do catálogo não conferem.' using errcode='22023';
  end if;

  select count(item->>'codigo_interno'),
         count(distinct item->>'codigo_interno')
    into code_count,distinct_code_count
    from jsonb_array_elements(p_rows) item;
  mapping_valid := code_count=row_count and distinct_code_count=row_count;
  stock_integral := not exists(
    select 1 from jsonb_array_elements(p_rows) item
    where (item->>'estoque')::numeric<>trunc((item->>'estoque')::numeric)
  );
  stock_nonnegative := not exists(
    select 1 from jsonb_array_elements(p_rows) item
    where (item->>'estoque')::numeric<0
  );
  fingerprint := encode(sha256(convert_to(p_rows::text,'UTF8')),'hex');

  perform pg_advisory_xact_lock(hashtextextended(
    p_organization_id::text||':'||p_source_id::text||':'||p_store_id, 73
  ));

  insert into private.catalog_stock_current(
    organization_id,source_id,store_id,product_id,codigo_interno,nome,categoria,estoque,
    variacoes_sem_id,variacoes_sem_codigo,snapshot_id,snapshot_at,active,updated_at
  )
  select p_organization_id,p_source_id,p_store_id,item->>'id',item->>'codigo_interno',
    item->>'nome',item->>'categoria',(item->>'estoque')::numeric,
    (item->>'variacoes_sem_id')::integer,(item->>'variacoes_sem_codigo')::integer,
    snapshot_id,p_snapshot_at,true,now()
  from jsonb_array_elements(p_rows) item
  on conflict (organization_id,source_id,store_id,product_id) do update set
    codigo_interno=excluded.codigo_interno,nome=excluded.nome,categoria=excluded.categoria,
    estoque=excluded.estoque,variacoes_sem_id=excluded.variacoes_sem_id,
    variacoes_sem_codigo=excluded.variacoes_sem_codigo,snapshot_id=excluded.snapshot_id,
    snapshot_at=excluded.snapshot_at,active=true,updated_at=now();

  update private.catalog_stock_current c set active=false,updated_at=now()
    where c.organization_id=p_organization_id and c.source_id=p_source_id and c.store_id=p_store_id
      and c.active and not exists(
        select 1 from jsonb_array_elements(p_rows) item where item->>'id'=c.product_id
      );

  insert into private.catalog_stock_current_state(
    id,organization_id,source_id,store_id,snapshot_at,product_count,total_stock,
    missing_variation_ids,missing_variation_codes,mapping_valid,stock_integral,
    stock_nonnegative,checksum,updated_at
  ) values (
    snapshot_id,p_organization_id,p_source_id,p_store_id,p_snapshot_at,row_count,total_stock,
    missing_ids,missing_codes,mapping_valid,stock_integral,stock_nonnegative,fingerprint,now()
  )
  on conflict (organization_id,source_id,store_id) do update set
    id=excluded.id,snapshot_at=excluded.snapshot_at,product_count=excluded.product_count,
    total_stock=excluded.total_stock,missing_variation_ids=excluded.missing_variation_ids,
    missing_variation_codes=excluded.missing_variation_codes,mapping_valid=excluded.mapping_valid,
    stock_integral=excluded.stock_integral,stock_nonnegative=excluded.stock_nonnegative,
    checksum=excluded.checksum,updated_at=now();

  insert into public.audit_events(organization_id,author_id,action,target,details)
  values(p_organization_id,p_actor_id,'catalog.auto_sync',p_source_id::text||':'||p_store_id,
    jsonb_build_object('snapshot_id',snapshot_id,'products',row_count,
      'missing_variation_ids',missing_ids,'missing_variation_codes',missing_codes,
      'mapping_valid',mapping_valid,'stock_integral',stock_integral));

  return jsonb_build_object('status','updated','snapshot_id',snapshot_id,
    'product_count',row_count,'total_stock',total_stock,'mapping_valid',mapping_valid,
    'stock_integral',stock_integral,'stock_nonnegative',stock_nonnegative,
    'missing_variation_ids',missing_ids,'missing_variation_codes',missing_codes,
    'checksum',fingerprint);
end $$;

create function private.sync_job_catalog(
  p_secret text,p_claim uuid,p_run_id uuid,p_run_claim_token uuid,
  p_snapshot_at timestamptz,p_expected_rows integer,p_expected_stock text,p_rows jsonb
) returns jsonb
language plpgsql security definer set search_path='' as $$
declare a private.sync_automations; r public.sync_runs; result jsonb;
begin
  a:=private.sync_job_authorize(p_secret,p_claim);
  if a.run_id is distinct from p_run_id or a.run_claim_token is distinct from p_run_claim_token
     or p_expected_stock is null or p_expected_stock !~ '^-?[0-9]{1,13}([.][0-9]{1,6})?$' then
    raise exception 'Vínculo ou quantidade do catálogo inválidos.' using errcode='42501';
  end if;
  select * into r from public.sync_runs
    where id=p_run_id and organization_id=a.organization_id
      and source_id=a.source_id and store_id=a.store_id and status='completed';
  if not found then
    raise exception 'Vendas ainda não foram consolidadas para esta concessão.' using errcode='42501';
  end if;
  result:=private.sync_catalog_current_core(a.organization_id,a.approved_by,a.source_id,a.store_id,
    p_snapshot_at,p_expected_rows,p_expected_stock::numeric,p_rows);
  update private.sync_automations set lease_until=now()+interval '15 minutes',updated_at=now()
    where id=a.id;
  return result;
end $$;

create function public.sync_job_catalog(
  p_secret text,p_claim uuid,p_run_id uuid,p_run_claim_token uuid,
  p_snapshot_at timestamptz,p_expected_rows integer,p_expected_stock text,p_rows jsonb
) returns jsonb
language sql security invoker set search_path='' as $$
  select private.sync_job_catalog(p_secret,p_claim,p_run_id,p_run_claim_token,
    p_snapshot_at,p_expected_rows,p_expected_stock,p_rows)
$$;

create or replace function private.catalog_stock_latest(p_source_id uuid,p_store_id text)
returns jsonb language plpgsql stable security definer set search_path='' as $$
declare
  org uuid := private.sync_source(p_source_id,p_store_id);
  state private.catalog_stock_current_state;
  fotografia public.catalog_stock_batches;
  qtd integer;
  linhas jsonb;
begin
  select * into state from private.catalog_stock_current_state s
    where s.organization_id=org and s.source_id=p_source_id and s.store_id=p_store_id;
  if found then
    select count(*),
      coalesce(jsonb_agg(jsonb_build_object('id',r.product_id,'codigo_interno',r.codigo_interno,
        'nome',r.nome,'categoria',r.categoria,'estoque',r.estoque)
        order by r.product_id),'[]'::jsonb)
      into qtd,linhas
      from private.catalog_stock_current r
      where r.organization_id=org and r.source_id=p_source_id and r.store_id=p_store_id
        and r.snapshot_id=state.id and r.active;
    if qtd<>state.product_count or qtd<1 or qtd>10000 then
      raise exception 'O catálogo automático não reconcilia com o último snapshot.'
        using errcode='22023';
    end if;
    return jsonb_build_object('found',true,'automatic',true,'store_id',p_store_id,
      'snapshot_id',state.id,'created_at',state.snapshot_at,'product_count',state.product_count,
      'total_stock',state.total_stock,'missing_variation_ids',state.missing_variation_ids,
      'missing_variation_codes',state.missing_variation_codes,'mapping_valid',state.mapping_valid,
      'stock_integral',state.stock_integral,'stock_nonnegative',state.stock_nonnegative,
      'products',linhas);
  end if;

  select * into fotografia from public.catalog_stock_batches b
    where b.organization_id=org and b.source_id=p_source_id and b.store_id=p_store_id
    order by b.created_at desc,b.id desc limit 1;
  if not found then
    return jsonb_build_object('found',false,'store_id',p_store_id);
  end if;
  select count(*),
    coalesce(jsonb_agg(jsonb_build_object('id',r.product_id,'codigo_interno',r.codigo_interno,
      'nome',r.nome,'categoria',r.categoria,'estoque',r.estoque)
      order by r.product_id),'[]'::jsonb)
    into qtd,linhas from public.catalog_stock_rows r
    where r.organization_id=org and r.batch_id=fotografia.id;
  if qtd<>fotografia.product_count or qtd>1000 or qtd<1 then
    raise exception 'A fotografia não reconcilia com os produtos armazenados.'
      using errcode='22023';
  end if;
  return jsonb_build_object('found',true,'automatic',false,'store_id',p_store_id,
    'snapshot_id',fotografia.id,'created_at',fotografia.created_at,
    'product_count',fotografia.product_count,'total_stock',fotografia.total_stock,
    'missing_variation_ids',fotografia.missing_variation_ids,
    'missing_variation_codes',fotografia.missing_variation_codes,'products',linhas);
end $$;

revoke all on function private.sync_catalog_current_core(uuid,uuid,uuid,text,timestamptz,integer,numeric,jsonb),
  private.sync_job_catalog(text,uuid,uuid,uuid,timestamptz,integer,text,jsonb),
  public.sync_job_catalog(text,uuid,uuid,uuid,timestamptz,integer,text,jsonb)
  from public,anon,authenticated,service_role;
-- A função privada é security definer e valida segredo + claim antes de qualquer escrita.
grant execute on function private.sync_job_catalog(text,uuid,uuid,uuid,timestamptz,integer,text,jsonb)
  to anon,authenticated;
grant execute on function public.sync_job_catalog(text,uuid,uuid,uuid,timestamptz,integer,text,jsonb)
  to anon,authenticated;

revoke all on function private.catalog_stock_latest(uuid,text) from public,anon,authenticated,service_role;
grant execute on function private.catalog_stock_latest(uuid,text) to authenticated;


create or replace function private.inventory_live_payload(p_org uuid,p_user uuid) returns jsonb
language plpgsql stable security definer set search_path='' as $
declare
  state private.catalog_stock_current_state;
  products jsonb := '[]'::jsonb;
  sales jsonb := '[]'::jsonb;
  snapshots jsonb := '[]'::jsonb;
  period_start date;
  period_end date;
  sales_synced_at timestamptz;
  coverage boolean := false;
  unmapped_sales_rows integer := 0;
  sales_integral boolean := true;
  catalog_stale boolean := false;
  sales_stale boolean := true;
  snapshot_date date;
begin
  if not exists(select 1 from public.app_users where user_id=p_user and organization_id=p_org and active) then
    raise exception 'Acesso negado.' using errcode='42501';
  end if;

  select * into state from private.catalog_stock_current_state s
    where s.organization_id=p_org
    order by s.snapshot_at desc,s.id desc limit 1;
  if not found then
    return jsonb_build_object('products','[]'::jsonb,'sales','[]'::jsonb,'snapshots','[]'::jsonb,
      'imports','[]'::jsonb,'metadata',jsonb_build_object('month_complete',false,
      'source','GestãoClick API','live',false,'live_blocked_reason','CATALOG_NOT_CONFIGURED'));
  end if;

  snapshot_date := (state.snapshot_at at time zone 'America/Fortaleza')::date;

  select r.period_start,r.period_end,r.finished_at,r.coverage_confirmed
    into period_start,period_end,sales_synced_at,coverage
    from public.sync_runs r
    where r.organization_id=p_org and r.source_id=state.source_id
      and r.store_id=state.store_id and r.status='completed'
    order by r.period_end desc,r.finished_at desc limit 1;
  coverage := coalesce(coverage,false);
  catalog_stale := state.snapshot_at < now()-interval '30 minutes';
  sales_stale := sales_synced_at is null or sales_synced_at < now()-interval '30 minutes'
    or period_end is null or period_end < snapshot_date-1;

  select count(*) into unmapped_sales_rows
    from public.sales_lines_current l
    join public.sales_line_versions v on v.id=l.version_id and v.organization_id=l.organization_id
    where l.organization_id=p_org and l.source_id=state.source_id and l.store_id=state.store_id
      and v.payload->>'status'='completed'
      and (v.payload->>'sale_date')::date between period_start and period_end
      and not exists(
        select 1 from private.catalog_stock_current c
        where c.organization_id=p_org and c.source_id=state.source_id and c.store_id=state.store_id
          and c.snapshot_id=state.id and c.active and c.product_id=v.payload->>'product_id'
      );

  select not exists(
    select 1 from public.sales_lines_current l
    join public.sales_line_versions v on v.id=l.version_id and v.organization_id=l.organization_id
    where l.organization_id=p_org and l.source_id=state.source_id and l.store_id=state.store_id
      and v.payload->>'status'='completed'
      and (v.payload->>'sale_date')::date between period_start and period_end
      and (
        (v.payload->>'quantity')::numeric<>trunc((v.payload->>'quantity')::numeric)
        or coalesce((v.payload->>'returned_quantity')::numeric,0)
           <>trunc(coalesce((v.payload->>'returned_quantity')::numeric,0))
      )
  ) into sales_integral;

  if not state.mapping_valid or not state.stock_integral or not state.stock_nonnegative then
    return jsonb_build_object('products','[]'::jsonb,'sales','[]'::jsonb,'snapshots','[]'::jsonb,
      'imports','[]'::jsonb,'metadata',jsonb_build_object(
        'month_complete',false,'source','GestãoClick API','live',true,'live_ready',false,
        'live_blocked_reason',case when not state.mapping_valid then 'PRODUCT_CODE_MAPPING_INVALID'
          when not state.stock_integral then 'FRACTIONAL_STOCK_UNSUPPORTED'
          else 'NEGATIVE_STOCK_UNSUPPORTED' end,
        'snapshot_date',snapshot_date,'created_at',state.snapshot_at,
        'catalog_updated_at',state.snapshot_at,'sales_synced_at',sales_synced_at,
        'coverage_confirmed',coverage,'unmapped_sales_rows',unmapped_sales_rows,
        'sales_precision_valid',sales_integral,'catalog_stale',catalog_stale,'sales_stale',sales_stale
      ));
  end if;

  select coalesce(jsonb_agg(
    jsonb_strip_nulls(jsonb_build_object(
      'codigo',c.codigo_interno,
      'nome',c.nome,
      'fornecedor','Não informado',
      'estoque',c.estoque::bigint,
      'prazo_entrega_dias',parameters.prazo_entrega_dias,
      'estoque_seguranca',parameters.estoque_seguranca,
      'cobertura_alvo_dias',parameters.cobertura_alvo_dias
    )) order by c.codigo_interno),'[]'::jsonb)
    into products
    from private.catalog_stock_current c
    left join public.product_parameters parameters
      on parameters.organization_id=p_org and parameters.codigo=c.codigo_interno
    where c.organization_id=p_org and c.source_id=state.source_id and c.store_id=state.store_id
      and c.snapshot_id=state.id and c.active;

  if sales_integral then
    select coalesce(jsonb_agg(jsonb_build_object(
      'codigo',mapped.codigo,'data',mapped.sale_date,'quantidade',mapped.quantity::bigint
    ) order by mapped.sale_date,mapped.codigo),'[]'::jsonb)
      into sales
      from (
        select c.codigo_interno as codigo,(v.payload->>'sale_date')::date as sale_date,
          sum((v.payload->>'quantity')::numeric-
              coalesce((v.payload->>'returned_quantity')::numeric,0)) as quantity
        from public.sales_lines_current l
        join public.sales_line_versions v on v.id=l.version_id and v.organization_id=l.organization_id
        join private.catalog_stock_current c on c.organization_id=p_org
          and c.source_id=state.source_id and c.store_id=state.store_id
          and c.snapshot_id=state.id and c.active
          and c.product_id=v.payload->>'product_id'
        where l.organization_id=p_org and l.source_id=state.source_id and l.store_id=state.store_id
          and v.payload->>'status'='completed'
          and (v.payload->>'sale_date')::date between period_start and period_end
        group by c.codigo_interno,(v.payload->>'sale_date')::date
        having sum((v.payload->>'quantity')::numeric-
                   coalesce((v.payload->>'returned_quantity')::numeric,0))>0
      ) mapped;
  end if;

  select coalesce(jsonb_agg(jsonb_build_object(
    'codigo',c.codigo_interno,'data',snapshot_date,'estoque',c.estoque::bigint
  ) order by c.codigo_interno),'[]'::jsonb)
    into snapshots
    from private.catalog_stock_current c
    where c.organization_id=p_org and c.source_id=state.source_id and c.store_id=state.store_id
      and c.snapshot_id=state.id and c.active;

  return jsonb_build_object(
    'products',products,'sales',sales,'snapshots',snapshots,'imports','[]'::jsonb,
    'metadata',jsonb_build_object(
      'batch_id',null,'snapshot_date',snapshot_date,'period_start',period_start,
      'period_end',period_end,'created_at',state.snapshot_at,'source','GestãoClick API',
      'month_complete',false,'live',true,'live_ready',true,
      'catalog_updated_at',state.snapshot_at,'sales_synced_at',sales_synced_at,
      'coverage_confirmed',coverage,'unmapped_sales_rows',unmapped_sales_rows,
      'sales_precision_valid',sales_integral,'catalog_stale',catalog_stale,'sales_stale',sales_stale,
      'demand_ready',sales_integral and coverage and unmapped_sales_rows=0
        and not catalog_stale and not sales_stale,
      'catalog_mapping_valid',state.mapping_valid,
      'catalog_missing_variation_ids',state.missing_variation_ids,
      'catalog_missing_variation_codes',state.missing_variation_codes
    )
  );
end $;

revoke all on function private.inventory_live_payload(uuid,uuid) from public,anon,authenticated,service_role;

create or replace function private.inventory_payload(p_org uuid,p_user uuid,p_month date default null) returns jsonb
language plpgsql stable security definer set search_path='' as $
declare
  batch public.inventory_imports;
  products jsonb;
  sales jsonb;
  snapshots jsonb;
  imports jsonb;
  month_end date;
  live_state boolean;
begin
  if not exists(select 1 from public.app_users where user_id=p_user and organization_id=p_org and active) then
    raise exception 'Acesso negado.' using errcode='42501';
  end if;

  if p_month is null then
    select exists(select 1 from private.catalog_stock_current_state s
      where s.organization_id=p_org) into live_state;
    if live_state then
      return private.inventory_live_payload(p_org,p_user);
    end if;
    select b.* into batch from public.inventory_imports b
      join public.inventory_current c on c.batch_id=b.id and c.organization_id=b.organization_id
      where b.organization_id=p_org;
  else
    if p_month <> date_trunc('month',p_month)::date
       or p_month >= date_trunc('month',now() at time zone 'America/Fortaleza')::date then
      raise exception 'Informe o primeiro dia de um mês encerrado.' using errcode='22023';
    end if;
    month_end := (p_month + interval '1 month - 1 day')::date;
    select b.* into batch from public.inventory_imports b
      where b.organization_id=p_org and b.snapshot_date=month_end
        and b.period_start<=p_month and b.period_end>=month_end
      order by b.ingestion_order desc limit 1;
  end if;

  if batch.id is null then
    return jsonb_build_object('products','[]'::jsonb,'sales','[]'::jsonb,'snapshots','[]'::jsonb,
      'imports','[]'::jsonb,'metadata',jsonb_build_object('month_complete',false,'source','CSV completo'));
  end if;

  select coalesce(jsonb_agg((to_jsonb(p)-'organization_id'-'batch_id') ||
    case when p_month is null and parameters.codigo is not null then jsonb_build_object(
      'prazo_entrega_dias',parameters.prazo_entrega_dias,'estoque_seguranca',parameters.estoque_seguranca,
      'cobertura_alvo_dias',parameters.cobertura_alvo_dias) else '{}'::jsonb end ||
    case when private.user_has_permission(p_user,'finance.view') then jsonb_build_object('custo_unitario',c.custo_unitario) else '{}'::jsonb end
    order by p.codigo),'[]'::jsonb) into products
    from public.inventory_products p
    left join public.inventory_costs c on c.organization_id=p.organization_id and c.batch_id=p.batch_id and c.codigo=p.codigo
    left join public.product_parameters parameters on parameters.organization_id=p.organization_id and parameters.codigo=p.codigo
    where p.organization_id=p_org and p.batch_id=batch.id;

  select coalesce(jsonb_agg(jsonb_build_object('codigo',s.codigo,'data',s.data,'quantidade',s.quantidade)
    order by s.data,s.codigo),'[]'::jsonb)
    into sales from public.inventory_sales s where s.organization_id=p_org and s.batch_id=batch.id;

  select coalesce(jsonb_agg(jsonb_build_object('codigo',s.codigo,'data',s.data,'estoque',s.estoque)
    order by s.data,s.codigo),'[]'::jsonb)
    into snapshots from (
      select distinct on (v.codigo,v.data) v.codigo,v.data,v.estoque
      from public.inventory_snapshot_versions v
      join public.inventory_imports b on b.organization_id=v.organization_id and b.id=v.batch_id
      where v.organization_id=p_org and v.data<=batch.snapshot_date
        and b.ingestion_order<=batch.ingestion_order
        and exists(select 1 from public.inventory_products p
          where p.organization_id=p_org and p.batch_id=batch.id and p.codigo=v.codigo)
      order by v.codigo,v.data,b.ingestion_order desc
    ) s;

  select coalesce(jsonb_agg(jsonb_build_object('id',b.id,'snapshot_date',b.snapshot_date,
    'period_start',b.period_start,'period_end',b.period_end,'created_at',b.created_at,'source',b.source)
    order by b.created_at desc),'[]'::jsonb)
    into imports from public.inventory_imports b where b.organization_id=p_org;

  return jsonb_build_object('products',products,'sales',sales,'snapshots',snapshots,'imports',imports,
    'metadata',jsonb_build_object('batch_id',batch.id,'snapshot_date',batch.snapshot_date,
      'period_start',batch.period_start,'period_end',batch.period_end,'created_at',batch.created_at,
      'source',batch.source,'month_complete',p_month is not null));
end $;

alter table private.quadro_pedidos_abertos
  add column if not exists automatic boolean not null default false;

create or replace function private.validate_sales_line(
  p_row jsonb,p_source_id uuid,p_store_id text,p_start date,p_end date
) returns jsonb
language plpgsql stable set search_path='' as $
declare k text; q numeric; ret numeric; d date;
begin
  if jsonb_typeof(p_row) is distinct from 'object' or exists(
    select 1 from jsonb_object_keys(p_row) x
    where x not in ('source_id','store_id','document_id','line_id','product_id','sku','product_name','category',
      'supplier','sale_date','status','quantity','returned_quantity','source_updated_at','sigla_unidade')
  ) then
    raise exception 'Campos de venda inválidos.' using errcode='22023';
  end if;
  foreach k in array array['source_id','store_id','document_id','line_id','product_id','sku','sale_date','status'] loop
    if jsonb_typeof(p_row->k) is distinct from 'string' or length(btrim(p_row->>k)) not between 1 and 120 then
      raise exception 'Identificador ou data inválida.' using errcode='22023';
    end if;
  end loop;
  if p_row->>'source_id'<>p_source_id::text or p_row->>'store_id'<>p_store_id
    or p_row->>'sale_date' !~ '^\d{4}-\d{2}-\d{2}
    or p_row->>'status' not in ('potential','separating','completed','cancelled','returned','unknown') then
    raise exception 'Escopo ou status da venda inválido.' using errcode='22023';
  end if;
  d:=(p_row->>'sale_date')::date;
  if d<p_start or d>p_end then raise exception 'Venda fora do período.' using errcode='22023'; end if;
  foreach k in array array['product_name','category','supplier'] loop
    if p_row ? k and (jsonb_typeof(p_row->k) is distinct from 'string' or length(p_row->>k)>300) then
      raise exception 'Descrição de produto inválida.' using errcode='22023';
    end if;
  end loop;
  if p_row ? 'sigla_unidade' and p_row->'sigla_unidade'<>'null'::jsonb then
    if jsonb_typeof(p_row->'sigla_unidade') is distinct from 'string'
      or length(p_row->>'sigla_unidade')>20
      or p_row->>'sigla_unidade' ~ '[[:cntrl:]]'
      or position(chr(8232) in p_row->>'sigla_unidade')>0
      or position(chr(8233) in p_row->>'sigla_unidade')>0 then
      raise exception 'Unidade de medida inválida.' using errcode='22023';
    end if;
  end if;
  foreach k in array array['quantity','returned_quantity'] loop
    if jsonb_typeof(p_row->k) is distinct from 'number' or p_row->>k !~ '^[0-9]+(\.[0-9]{1,6})?
      or (p_row->>k)::numeric>1e9 then raise exception 'Quantidade inválida.' using errcode='22023'; end if;
  end loop;
  q:=(p_row->>'quantity')::numeric; ret:=(p_row->>'returned_quantity')::numeric;
  if ret>q then raise exception 'Devolução maior que a quantidade.' using errcode='22023'; end if;
  if p_row ? 'source_updated_at' and p_row->'source_updated_at'<>'null'::jsonb then
    if jsonb_typeof(p_row->'source_updated_at')<>'string' or length(p_row->>'source_updated_at')>40
      or p_row->>'source_updated_at' !~ '^\d{4}-\d{2}-\d{2}T.*(Z|[+-]\d{2}:\d{2})
      or (p_row->>'source_updated_at')::timestamptz>now()+interval '5 minutes' then
      raise exception 'Instante da alteração inválido.' using errcode='22023';
    end if;
  end if;
  return p_row;
end $;

create or replace function private.pedidos_abertos_ler(p_source_id uuid,p_store_id text) returns jsonb
language plpgsql stable security definer set search_path='' as $
declare org uuid:=private.sync_source(p_source_id,p_store_id);
begin
  perform private.require_permission('inventory.view');
  return coalesce((select jsonb_build_object('inicio',inicio,'fim',fim,'consultado_em',consultado_em,
    'produtos',produtos,'automatic',automatic)
    from private.quadro_pedidos_abertos
    where organization_id=org and source_id=p_source_id and store_id=p_store_id),'{}'::jsonb);
end $;

create or replace function private.pedidos_abertos_salvar(
  p_source_id uuid,p_store_id text,p_inicio date,p_fim date,
  p_consultado_em timestamptz,p_produtos jsonb
) returns boolean
language plpgsql security definer set search_path='' as $
declare org uuid:=private.sync_source(p_source_id,p_store_id); item jsonb; campo text;
begin
  perform private.require_permission('inventory.view');
  if p_inicio is null or p_fim is null or p_fim-p_inicio not between 0 and 6
    or p_fim>(now() at time zone 'America/Fortaleza')::date or p_consultado_em is null
    or p_consultado_em not between now()-interval '30 minutes' and now()+interval '1 minute'
    or jsonb_typeof(p_produtos) is distinct from 'array' or jsonb_array_length(p_produtos)>20000
    or octet_length(p_produtos::text)>2000000 then raise exception 'Consulta de pedidos inválida'; end if;
  for item in select value from jsonb_array_elements(p_produtos) loop
    if jsonb_typeof(item) is distinct from 'object' or not item ?& array['id','separacao','andamento']
      or (select count(*) from jsonb_object_keys(item))<>3 or jsonb_typeof(item->'id') is distinct from 'string'
      or item->>'id' !~ '^[0-9]{1,30} then raise exception 'Produto inválido'; end if;
    foreach campo in array array['separacao','andamento'] loop
      if item->campo <> 'null'::jsonb and (jsonb_typeof(item->campo)<>'string'
        or item->>campo !~ '^[0-9]{1,18}(\.[0-9]{1,6})?)
      then raise exception 'Quantidade inválida'; end if;
    end loop;
  end loop;
  if (select count(distinct x->>'id') from jsonb_array_elements(p_produtos) x)<>jsonb_array_length(p_produtos)
  then raise exception 'Produto duplicado'; end if;
  insert into private.quadro_pedidos_abertos as q
    (organization_id,source_id,store_id,inicio,fim,consultado_em,produtos,automatic)
  values(org,p_source_id,p_store_id,p_inicio,p_fim,p_consultado_em,p_produtos,false)
  on conflict(organization_id,source_id,store_id) do update set inicio=excluded.inicio,fim=excluded.fim,
    consultado_em=excluded.consultado_em,produtos=excluded.produtos,automatic=false
    where q.consultado_em<excluded.consultado_em;
  return found;
end $;

create function private.sync_job_pedidos_abertos(
  p_secret text,p_claim uuid,p_run_id uuid,p_run_claim_token uuid,p_produtos jsonb
) returns jsonb
language plpgsql security definer set search_path='' as $$
declare
  a private.sync_automations;
  r public.sync_runs;
  v_inicio date;
  v_fim date;
  item jsonb;
  campo text;
  v_rows integer;
begin
  a:=private.sync_job_authorize(p_secret,p_claim);
  if a.run_id is distinct from p_run_id or a.run_claim_token is distinct from p_run_claim_token then
    raise exception 'Vínculo do job de pedidos inválido.' using errcode='42501';
  end if;
  select * into r from public.sync_runs
    where id=p_run_id and organization_id=a.organization_id
      and source_id=a.source_id and store_id=a.store_id and status='completed';
  if not found then raise exception 'Vendas ainda não foram consolidadas.' using errcode='42501'; end if;
  v_fim:=r.period_end;
  if v_fim is null or v_fim>(now() at time zone 'America/Fortaleza')::date then
    raise exception 'Janela de pedidos fora do calendário permitido.' using errcode='22023';
  end if;
  if v_fim < (now() at time zone 'America/Fortaleza')::date-1 then
    return jsonb_build_object('status','skipped','reason','historical_window');
  end if;
  v_inicio:=greatest(r.period_start,v_fim-6);
  if v_inicio is null or v_fim-v_inicio not between 0 and 6 then
    raise exception 'Janela de pedidos inválida.' using errcode='22023';
  end if;
  if jsonb_typeof(p_produtos) is distinct from 'array'
    or jsonb_array_length(p_produtos)>10000
    or octet_length(p_produtos::text)>2000000 then
    raise exception 'Quadro de pedidos inválido.' using errcode='22023';
  end if;
  for item in select value from jsonb_array_elements(p_produtos) loop
    if jsonb_typeof(item) is distinct from 'object'
      or not item ?& array['id','separacao','andamento']
      or (select count(*) from jsonb_object_keys(item))<>3
      or jsonb_typeof(item->'id') is distinct from 'string'
      or item->>'id' !~ '^[0-9]{1,30}$' then
      raise exception 'Produto do quadro de pedidos inválido.' using errcode='22023';
    end if;
    foreach campo in array array['separacao','andamento'] loop
      if item->campo <> 'null'::jsonb and (
        jsonb_typeof(item->campo) is distinct from 'string'
        or item->>campo !~ '^[0-9]{1,18}(\.[0-9]{1,6})?$'
      ) then
        raise exception 'Quantidade do quadro de pedidos inválida.' using errcode='22023';
      end if;
    end loop;
  end loop;
  if (select count(distinct x.item->>'id') from jsonb_array_elements(p_produtos) as x(item))
     <> jsonb_array_length(p_produtos) then
    raise exception 'Produto duplicado no quadro de pedidos.' using errcode='22023';
  end if;
  if exists (
    select 1 from jsonb_array_elements(p_produtos) as x(item)
    where not exists (
      select 1 from public.sales_lines_current l
      join public.sales_line_versions v on v.id=l.version_id and v.organization_id=l.organization_id
      where l.organization_id=a.organization_id and l.source_id=a.source_id and l.store_id=a.store_id
        and v.payload->>'product_id'=x.item->>'id'
        and (v.payload->>'sale_date')::date between v_inicio and v_fim
        and v.payload->>'status' in ('separating','potential')
    )
  ) then
    raise exception 'Produto do quadro não pertence às vendas consolidadas.' using errcode='42501';
  end if;

  insert into private.quadro_pedidos_abertos as q
    (organization_id,source_id,store_id,inicio,fim,consultado_em,produtos,automatic)
  values(a.organization_id,a.source_id,a.store_id,v_inicio,v_fim,now(),p_produtos,true)
  on conflict(organization_id,source_id,store_id) do update set
    inicio=excluded.inicio,fim=excluded.fim,consultado_em=excluded.consultado_em,
    produtos=excluded.produtos,automatic=true
    where q.consultado_em<excluded.consultado_em;
  get diagnostics v_rows=row_count;
  update private.sync_automations set
    lease_until=now()+make_interval(mins=>greatest(1,least(1440,coalesce(a.interval_minutes,15)))),
    updated_at=now()
    where id=a.id;
  if v_rows=0 then
    return jsonb_build_object('status','preserved_newer','product_count',jsonb_array_length(p_produtos));
  end if;
  insert into public.audit_events(organization_id,author_id,action,target,details)
  values(a.organization_id,a.approved_by,'orders.open_auto_sync',a.source_id::text||':'||a.store_id,
    jsonb_build_object('products',jsonb_array_length(p_produtos),'period_start',v_inicio,'period_end',v_fim));
  return jsonb_build_object('status','updated','product_count',jsonb_array_length(p_produtos),
    'period_start',v_inicio,'period_end',v_fim);
end $$;

create function public.sync_job_pedidos_abertos(
  p_secret text,p_claim uuid,p_run_id uuid,p_run_claim_token uuid,p_produtos jsonb
) returns jsonb
language sql security invoker set search_path='' as $$
  select private.sync_job_pedidos_abertos(p_secret,p_claim,p_run_id,p_run_claim_token,p_produtos)
$$;

revoke all on function private.sync_job_pedidos_abertos(text,uuid,uuid,uuid,jsonb),
  public.sync_job_pedidos_abertos(text,uuid,uuid,uuid,jsonb) from public,anon,authenticated,service_role;
grant execute on function private.sync_job_pedidos_abertos(text,uuid,uuid,uuid,jsonb) to anon,authenticated;
grant execute on function public.sync_job_pedidos_abertos(text,uuid,uuid,uuid,jsonb) to anon,authenticated;


create function private.sync_job_partial_failure(p_secret text,p_claim uuid) returns jsonb
language plpgsql security definer set search_path='' as $
declare a private.sync_automations; v_minutes integer;
begin
  a:=private.sync_job_authorize(p_secret,p_claim);
  if a.run_id is null or not exists(
    select 1 from public.sync_runs r where r.id=a.run_id and r.organization_id=a.organization_id
      and r.source_id=a.source_id and r.store_id=a.store_id and r.status='completed'
  ) then
    raise exception 'Não há lote consolidado para reagendar.' using errcode='42501';
  end if;
  v_minutes:=greatest(1,least(1440,coalesce(a.interval_minutes,15)));
  update private.sync_automations set next_due=now()+make_interval(mins=>v_minutes),
    claim=null,lease_until=null,last_error_code='SYNC_PARTIAL',updated_at=now()
    where id=a.id;
  insert into public.audit_events(organization_id,author_id,action,target,details)
  values(a.organization_id,a.approved_by,'integrations.automation.partial_failure',a.id::text,
    jsonb_build_object('run_id',a.run_id,'retry_minutes',v_minutes));
  return jsonb_build_object('status','retry_scheduled','retry_minutes',v_minutes);
end $;

create function public.sync_job_partial_failure(p_secret text,p_claim uuid) returns jsonb
language sql security invoker set search_path='' as $
  select private.sync_job_partial_failure(p_secret,p_claim)
$;

revoke all on function private.sync_job_partial_failure(text,uuid),
  public.sync_job_partial_failure(text,uuid) from public,anon,authenticated,service_role;
grant execute on function private.sync_job_partial_failure(text,uuid) to anon,authenticated;
grant execute on function public.sync_job_partial_failure(text,uuid) to anon,authenticated;


create or replace function private.sync_automation_reschedule_interval()
returns trigger
language plpgsql
set search_path=''
as $
declare minutes integer;
begin
  if new.last_success is distinct from old.last_success and new.last_error_code is null then
    minutes:=greatest(1,least(1440,coalesce(new.interval_minutes,15)));
    new.next_due:=now()+make_interval(mins=>minutes);
  end if;
  return new;
end $;

drop trigger if exists sync_automations_interval_minutes on private.sync_automations;
create trigger sync_automations_interval_minutes
before update of last_success on private.sync_automations
for each row
execute function private.sync_automation_reschedule_interval();

notify pgrst,'reload schema';
commit;
