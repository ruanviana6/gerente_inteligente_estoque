-- Renomeia variáveis locais em private.sync_catalog_current_core para evitar
-- ambiguidade (SQLSTATE 42702) com colunas no ON CONFLICT (..., product_id).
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
language plpgsql
security definer
set search_path = ''
as $function$
declare
  v_linha jsonb;
  v_product_id text;
  v_code text;
  v_product_name text;
  v_category_name text;
  v_stock_text text;
  v_missing_ids_text text;
  v_missing_codes_text text;
  v_row_count integer;
  v_total_stock numeric := 0;
  v_missing_ids integer := 0;
  v_missing_codes integer := 0;
  v_code_count integer;
  v_distinct_code_count integer;
  v_mapping_valid boolean;
  v_stock_integral boolean;
  v_stock_nonnegative boolean;
  v_fingerprint text;
  v_snapshot_id uuid := gen_random_uuid();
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

  v_row_count := jsonb_array_length(p_rows);
  for v_linha in select value from jsonb_array_elements(p_rows) loop
    if jsonb_typeof(v_linha) is distinct from 'object'
       or not (v_linha ?& array['id','codigo_interno','nome','categoria','estoque',
                              'variacoes_sem_id','variacoes_sem_codigo'])
       or exists(select 1 from jsonb_object_keys(v_linha) k
                 where k <> all(array['id','codigo_interno','nome','categoria','estoque',
                                      'variacoes_sem_id','variacoes_sem_codigo'])) then
      raise exception 'Campos do catálogo fora do contrato.' using errcode='22023';
    end if;
    v_product_id := v_linha->>'id';
    v_code := v_linha->>'codigo_interno';
    v_product_name := v_linha->>'nome';
    v_category_name := v_linha->>'categoria';
    v_stock_text := v_linha->>'estoque';
    v_missing_ids_text := v_linha->>'variacoes_sem_id';
    v_missing_codes_text := v_linha->>'variacoes_sem_codigo';
    if jsonb_typeof(v_linha->'id') is distinct from 'string'
       or v_product_id !~ '^[0-9]{1,30}$' or v_product_id::numeric<=0
       or jsonb_typeof(v_linha->'codigo_interno') not in ('null','string')
       or (v_code is not null and (length(btrim(v_code)) not between 1 and 100 or v_code ~ '[<>[:cntrl:]]'))
       or jsonb_typeof(v_linha->'nome') is distinct from 'string'
       or length(btrim(v_product_name)) not between 1 and 200 or v_product_name ~ '[<>[:cntrl:]]'
       or jsonb_typeof(v_linha->'categoria') not in ('null','string')
       or (v_category_name is not null and
           (length(btrim(v_category_name)) not between 1 and 200 or v_category_name ~ '[<>[:cntrl:]]'))
       or jsonb_typeof(v_linha->'estoque') is distinct from 'string'
       or v_stock_text !~ '^-?[0-9]{1,10}([.][0-9]{1,6})?$'
       or abs(v_stock_text::numeric)>1000000000
       or jsonb_typeof(v_linha->'variacoes_sem_id') is distinct from 'number'
       or v_missing_ids_text !~ '^[0-9]{1,3}$' or v_missing_ids_text::integer>100
       or jsonb_typeof(v_linha->'variacoes_sem_codigo') is distinct from 'number'
       or v_missing_codes_text !~ '^[0-9]{1,3}$' or v_missing_codes_text::integer>100 then
      raise exception 'Dados de produto ou saldo inválidos.' using errcode='22023';
    end if;
    v_total_stock := v_total_stock + v_stock_text::numeric;
    v_missing_ids := v_missing_ids + v_missing_ids_text::integer;
    v_missing_codes := v_missing_codes + v_missing_codes_text::integer;
  end loop;

  if (select count(distinct item->>'id') from jsonb_array_elements(p_rows) item)<>v_row_count
     or v_total_stock<>p_expected_stock then
    raise exception 'IDs ou soma do catálogo não conferem.' using errcode='22023';
  end if;

  select count(item->>'codigo_interno'),
         count(distinct item->>'codigo_interno')
    into v_code_count, v_distinct_code_count
    from jsonb_array_elements(p_rows) item;
  v_mapping_valid := v_code_count=v_row_count and v_distinct_code_count=v_row_count;
  v_stock_integral := not exists(
    select 1 from jsonb_array_elements(p_rows) item
    where (item->>'estoque')::numeric<>trunc((item->>'estoque')::numeric)
  );
  v_stock_nonnegative := not exists(
    select 1 from jsonb_array_elements(p_rows) item
    where (item->>'estoque')::numeric<0
  );
  v_fingerprint := encode(sha256(convert_to(p_rows::text,'UTF8')),'hex');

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
    v_snapshot_id,p_snapshot_at,true,now()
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
    v_snapshot_id,p_organization_id,p_source_id,p_store_id,p_snapshot_at,v_row_count,v_total_stock,
    v_missing_ids,v_missing_codes,v_mapping_valid,v_stock_integral,v_stock_nonnegative,v_fingerprint,now()
  )
  on conflict (organization_id,source_id,store_id) do update set
    id=excluded.id,snapshot_at=excluded.snapshot_at,product_count=excluded.product_count,
    total_stock=excluded.total_stock,missing_variation_ids=excluded.missing_variation_ids,
    missing_variation_codes=excluded.missing_variation_codes,mapping_valid=excluded.mapping_valid,
    stock_integral=excluded.stock_integral,stock_nonnegative=excluded.stock_nonnegative,
    checksum=excluded.checksum,updated_at=now();

  insert into public.audit_events(organization_id,author_id,action,target,details)
  values(p_organization_id,p_actor_id,'catalog.auto_sync',p_source_id::text||':'||p_store_id,
    jsonb_build_object('snapshot_id',v_snapshot_id,'products',v_row_count,
      'missing_variation_ids',v_missing_ids,'missing_variation_codes',v_missing_codes,
      'mapping_valid',v_mapping_valid,'stock_integral',v_stock_integral));

  return jsonb_build_object('status','updated','snapshot_id',v_snapshot_id,
    'product_count',v_row_count,'total_stock',v_total_stock,'mapping_valid',v_mapping_valid,
    'stock_integral',v_stock_integral,'stock_nonnegative',v_stock_nonnegative,
    'missing_variation_ids',v_missing_ids,'missing_variation_codes',v_missing_codes,
    'checksum',v_fingerprint);
end $function$;

notify pgrst, 'reload schema';
