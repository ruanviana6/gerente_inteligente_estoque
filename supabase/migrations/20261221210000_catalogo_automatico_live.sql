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
grant execute on function public.sync_job_catalog(text,uuid,uuid,uuid,timestamptz,integer,text,jsonb)
  to anon,authenticated;

revoke all on function private.catalog_stock_latest(uuid,text) from public,anon,authenticated,service_role;
grant execute on function private.catalog_stock_latest(uuid,text) to authenticated;

notify pgrst,'reload schema';
commit;
