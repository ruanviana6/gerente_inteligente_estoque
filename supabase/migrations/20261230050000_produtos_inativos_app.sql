-- Permite inativar/ocultar produtos somente no app (sem alterar o GestãoClick),
-- persistido por organização no Supabase com RLS ativo e acesso via RPCs fechadas.

create table if not exists public.inactive_products (
  organization_id uuid not null references public.organizations(id) on delete cascade,
  product_id text not null,
  codigo_interno text,
  product_name text,
  inactivated_by uuid not null references auth.users(id),
  inactivated_at timestamptz not null default now(),
  primary key (organization_id, product_id),
  check (length(btrim(product_id)) between 1 and 120 and product_id !~ '[<>[:cntrl:]]'),
  check (codigo_interno is null or (length(btrim(codigo_interno)) between 1 and 120 and codigo_interno !~ '[<>[:cntrl:]]')),
  check (product_name is null or (length(btrim(product_name)) between 1 and 200 and product_name !~ '[<>[:cntrl:]]'))
);

create index if not exists inactive_products_org_at_idx
  on public.inactive_products (organization_id, inactivated_at desc);

alter table public.inactive_products enable row level security;
alter table public.inactive_products force row level security;

revoke all on table public.inactive_products from public, anon, authenticated;

create or replace function private.inactive_products_list()
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  org uuid := private.require_permission('inventory.view');
  resultado jsonb;
begin
  select coalesce(
           jsonb_agg(
             jsonb_build_object(
               'product_id', p.product_id,
               'codigo_interno', p.codigo_interno,
               'product_name', p.product_name,
               'inactivated_at', p.inactivated_at
             )
             order by coalesce(p.product_name, p.product_id), p.product_id
           ),
           '[]'::jsonb
         )
    into resultado
    from public.inactive_products p
   where p.organization_id = org;

  return resultado;
end $$;

create or replace function private.inactive_products_set(p_items jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  org uuid := private.require_permission('parameters.edit');
  item jsonb;
  v_product_id text;
  v_codigo text;
  v_nome text;
  v_inativo boolean;
  v_inativados integer := 0;
  v_reativados integer := 0;
  v_total integer := 0;
begin
  if p_items is null or jsonb_typeof(p_items) is distinct from 'array'
     or jsonb_array_length(p_items) > 1000 then
    raise exception 'Lista de produtos para visibilidade inválida.' using errcode = '22023';
  end if;

  perform pg_advisory_xact_lock(hashtextextended('inactive_products:' || org::text, 0));

  for item in select value from jsonb_array_elements(p_items) loop
    if jsonb_typeof(item) is distinct from 'object'
       or exists (
         select 1 from jsonb_object_keys(item) k
          where k not in ('product_id', 'codigo_interno', 'product_name', 'inactive')
       )
       or jsonb_typeof(item->'product_id') is distinct from 'string'
       or jsonb_typeof(item->'inactive') is distinct from 'boolean' then
      raise exception 'Item de visibilidade de produto inválido.' using errcode = '22023';
    end if;

    v_product_id := btrim(item->>'product_id');
    if length(v_product_id) not between 1 and 120 or v_product_id ~ '[<>[:cntrl:]]' then
      raise exception 'Identificador do produto inválido.' using errcode = '22023';
    end if;

    v_codigo := nullif(btrim(coalesce(item->>'codigo_interno', '')), '');
    if v_codigo is not null and (length(v_codigo) > 120 or v_codigo ~ '[<>[:cntrl:]]') then
      raise exception 'Código interno do produto inválido.' using errcode = '22023';
    end if;

    v_nome := nullif(btrim(coalesce(item->>'product_name', '')), '');
    if v_nome is not null and (length(v_nome) > 200 or v_nome ~ '[<>[:cntrl:]]') then
      raise exception 'Nome do produto inválido.' using errcode = '22023';
    end if;

    v_inativo := (item->>'inactive')::boolean;

    if v_inativo then
      insert into public.inactive_products (
        organization_id, product_id, codigo_interno, product_name, inactivated_by, inactivated_at
      )
      values (org, v_product_id, v_codigo, v_nome, auth.uid(), now())
      on conflict (organization_id, product_id) do update set
        codigo_interno = coalesce(excluded.codigo_interno, public.inactive_products.codigo_interno),
        product_name = coalesce(excluded.product_name, public.inactive_products.product_name),
        inactivated_by = excluded.inactivated_by,
        inactivated_at = now();
      v_inativados := v_inativados + 1;
    else
      delete from public.inactive_products
       where organization_id = org
         and product_id = v_product_id;
      if found then
        v_reativados := v_reativados + 1;
      end if;
    end if;
  end loop;

  select count(*) into v_total
    from public.inactive_products
   where organization_id = org;

  insert into public.audit_events (organization_id, author_id, action, target, details)
  values (
    org,
    auth.uid(),
    'products.visibility',
    'catalog',
    jsonb_build_object(
      'inactivated', v_inativados,
      'reactivated', v_reativados,
      'total_inactive', v_total
    )
  );

  return jsonb_build_object(
    'inactivated', v_inativados,
    'reactivated', v_reativados,
    'total_inactive', v_total
  );
end $$;

create or replace function public.inactive_products_list()
returns jsonb
language sql
stable
set search_path = ''
as $$
  select private.inactive_products_list()
$$;

create or replace function public.inactive_products_set(p_items jsonb)
returns jsonb
language sql
set search_path = ''
as $$
  select private.inactive_products_set(p_items)
$$;

revoke all on function private.inactive_products_list() from public, anon, authenticated, service_role;
revoke all on function private.inactive_products_set(jsonb) from public, anon, authenticated, service_role;
revoke all on function public.inactive_products_list() from public, anon, authenticated, service_role;
revoke all on function public.inactive_products_set(jsonb) from public, anon, authenticated, service_role;

grant execute on function public.inactive_products_list() to authenticated;
grant execute on function public.inactive_products_set(jsonb) to authenticated;

notify pgrst, 'reload schema';
