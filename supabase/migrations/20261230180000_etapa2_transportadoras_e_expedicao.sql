-- Etapa 2 do ROADMAP:
-- 1. Tabela public.carriers (Transportadoras/excursões no Supabase com RLS e RPCs fechadas).
-- 2. RPC expedicao_historico_pedido (linha do tempo comprovada por pedido).
-- 3. RPC expedicao_divergencias (divergências reais registradas em private.conferencia_itens).

create table if not exists public.carriers (
  id uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  nome text not null,
  telefone text not null default '',
  estados text[] not null,
  cidades text[] not null,
  recebimento text not null default '',
  entrega text not null default '',
  endereco text not null default '',
  observacoes text not null default '',
  created_by uuid references auth.users(id),
  updated_by uuid references auth.users(id),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (length(btrim(nome)) between 1 and 180 and nome !~ '[<>[:cntrl:]]'),
  check (length(telefone) <= 80 and telefone !~ '[<>[:cntrl:]]'),
  check (cardinality(estados) between 1 and 27),
  check (cardinality(cidades) between 1 and 200),
  check (length(recebimento) <= 180 and recebimento !~ '[<>[:cntrl:]]'),
  check (length(entrega) <= 180 and entrega !~ '[<>[:cntrl:]]'),
  check (length(endereco) <= 260 and endereco !~ '[<>[:cntrl:]]'),
  check (length(observacoes) <= 600 and observacoes !~ '[<>]')
);

create index if not exists carriers_org_nome_idx
  on public.carriers (organization_id, lower(nome));

create index if not exists carriers_org_updated_idx
  on public.carriers (organization_id, updated_at desc);

alter table public.carriers enable row level security;
alter table public.carriers force row level security;

revoke all on table public.carriers from public, anon, authenticated;

create or replace function private.carriers_require_read()
returns uuid
language plpgsql
stable
security definer
set search_path = ''
as $$
begin
  if private.has_permission('shipping.manage') then
    return private.require_permission('shipping.manage');
  end if;
  return private.require_permission('inventory.view');
end $$;

create or replace function private.carriers_list()
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  org uuid := private.carriers_require_read();
  resultado jsonb;
begin
  select coalesce(
           jsonb_agg(
             jsonb_build_object(
               'id', c.id::text,
               'nome', c.nome,
               'telefone', c.telefone,
               'estados', to_jsonb(c.estados),
               'cidades', to_jsonb(c.cidades),
               'recebimento', c.recebimento,
               'entrega', c.entrega,
               'endereco', c.endereco,
               'observacoes', c.observacoes,
               'atualizado_em', to_char(c.updated_at at time zone 'America/Fortaleza', 'DD/MM/YYYY HH24:MI'),
               'updated_at', c.updated_at
             )
             order by lower(c.nome), c.id
           ),
           '[]'::jsonb
         )
    into resultado
    from public.carriers c
   where c.organization_id = org;

  return resultado;
end $$;

create or replace function private.carriers_upsert(p_item jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  org uuid := private.require_permission('shipping.manage');
  v_id uuid;
  v_nome text;
  v_telefone text;
  v_estados text[];
  v_cidades text[];
  v_recebimento text;
  v_entrega text;
  v_endereco text;
  v_observacoes text;
  v_row public.carriers%rowtype;
begin
  if p_item is null or jsonb_typeof(p_item) is distinct from 'object' then
    raise exception 'Payload de transportadora inválido.' using errcode = '22023';
  end if;

  if exists (
    select 1
      from jsonb_object_keys(p_item) k
     where k not in ('id', 'nome', 'telefone', 'estados', 'cidades', 'recebimento', 'entrega', 'endereco', 'observacoes')
  ) then
    raise exception 'Campos desconhecidos no cadastro de transportadora.' using errcode = '22023';
  end if;

  v_nome := regexp_replace(btrim(coalesce(p_item->>'nome', '')), '\s+', ' ', 'g');
  if length(v_nome) not between 1 and 180 or v_nome ~ '[<>[:cntrl:]]' then
    raise exception 'Informe um nome válido para a transportadora.' using errcode = '22023';
  end if;

  v_telefone := regexp_replace(btrim(coalesce(p_item->>'telefone', '')), '\s+', ' ', 'g');
  if length(v_telefone) > 80 or v_telefone ~ '[<>[:cntrl:]]' then
    raise exception 'Telefone inválido.' using errcode = '22023';
  end if;

  if jsonb_typeof(p_item->'estados') is distinct from 'array' then
    raise exception 'Selecione pelo menos um estado (UF).' using errcode = '22023';
  end if;
  select array_agg(distinct upper(btrim(val)) order by upper(btrim(val)))
    into v_estados
    from jsonb_array_elements_text(p_item->'estados') val
   where upper(btrim(val)) in (
     'AC','AL','AP','AM','BA','CE','DF','ES','GO','MA','MT','MS','MG',
     'PA','PB','PR','PE','PI','RJ','RN','RS','RO','RR','SC','SP','SE','TO'
   );
  if v_estados is null or cardinality(v_estados) < 1 then
    raise exception 'Selecione pelo menos um estado (UF) válido.' using errcode = '22023';
  end if;

  if jsonb_typeof(p_item->'cidades') is distinct from 'array' then
    raise exception 'Informe pelo menos uma cidade atendida.' using errcode = '22023';
  end if;
  select array_agg(limpa order by ord)
    into v_cidades
    from (
      select min(ord) as ord, limpa
        from (
          select ord, regexp_replace(btrim(val), '\s+', ' ', 'g') as limpa
            from jsonb_array_elements_text(p_item->'cidades') with ordinality as t(val, ord)
        ) s
       where length(limpa) between 1 and 120
         and limpa !~ '[<>[:cntrl:]]'
       group by limpa
    ) dedup;
  if v_cidades is null or cardinality(v_cidades) not between 1 and 200 then
    raise exception 'Informe entre 1 e 200 cidades válidas.' using errcode = '22023';
  end if;

  v_recebimento := regexp_replace(btrim(coalesce(p_item->>'recebimento', '')), '\s+', ' ', 'g');
  v_entrega := regexp_replace(btrim(coalesce(p_item->>'entrega', '')), '\s+', ' ', 'g');
  v_endereco := regexp_replace(btrim(coalesce(p_item->>'endereco', '')), '\s+', ' ', 'g');
  v_observacoes := btrim(coalesce(p_item->>'observacoes', ''));

  if length(v_recebimento) > 180 or v_recebimento ~ '[<>[:cntrl:]]'
     or length(v_entrega) > 180 or v_entrega ~ '[<>[:cntrl:]]'
     or length(v_endereco) > 260 or v_endereco ~ '[<>[:cntrl:]]'
     or length(v_observacoes) > 600 or v_observacoes ~ '[<>]' then
    raise exception 'Dados complementares da transportadora inválidos.' using errcode = '22023';
  end if;

  if nullif(btrim(coalesce(p_item->>'id', '')), '') is not null then
    begin
      v_id := (btrim(p_item->>'id'))::uuid;
    exception when invalid_text_representation then
      raise exception 'Identificador da transportadora inválido.' using errcode = '22023';
    end;
  else
    v_id := null;
  end if;

  if v_id is not null then
    update public.carriers
       set nome = v_nome,
           telefone = v_telefone,
           estados = v_estados,
           cidades = v_cidades,
           recebimento = v_recebimento,
           entrega = v_entrega,
           endereco = v_endereco,
           observacoes = v_observacoes,
           updated_by = auth.uid(),
           updated_at = now()
     where organization_id = org
       and id = v_id
     returning * into v_row;
  end if;

  if v_row.id is null then
    insert into public.carriers (
      id, organization_id, nome, telefone, estados, cidades,
      recebimento, entrega, endereco, observacoes, created_by, updated_by
    )
    values (
      coalesce(v_id, gen_random_uuid()), org, v_nome, v_telefone, v_estados, v_cidades,
      v_recebimento, v_entrega, v_endereco, v_observacoes, auth.uid(), auth.uid()
    )
    returning * into v_row;
  end if;

  return jsonb_build_object(
    'id', v_row.id::text,
    'nome', v_row.nome,
    'telefone', v_row.telefone,
    'estados', to_jsonb(v_row.estados),
    'cidades', to_jsonb(v_row.cidades),
    'recebimento', v_row.recebimento,
    'entrega', v_row.entrega,
    'endereco', v_row.endereco,
    'observacoes', v_row.observacoes,
    'atualizado_em', to_char(v_row.updated_at at time zone 'America/Fortaleza', 'DD/MM/YYYY HH24:MI'),
    'updated_at', v_row.updated_at
  );
end $$;

create or replace function private.carriers_delete(p_id uuid)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  org uuid := private.require_permission('shipping.manage');
begin
  if p_id is null then
    raise exception 'Identificador da transportadora obrigatório.' using errcode = '22023';
  end if;
  delete from public.carriers
   where organization_id = org
     and id = p_id;
  return found;
end $$;

create or replace function private.carriers_import(p_items jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  org uuid := private.require_permission('shipping.manage');
  item jsonb;
  v_exist_id uuid;
  v_nome text;
  v_importadas integer := 0;
  v_atualizadas integer := 0;
begin
  if p_items is null or jsonb_typeof(p_items) is distinct from 'array'
     or jsonb_array_length(p_items) > 500 then
    raise exception 'Lista de importação de transportadoras inválida (máximo 500).' using errcode = '22023';
  end if;

  perform pg_advisory_xact_lock(hashtextextended('carriers_import:' || org::text, 0));

  for item in select value from jsonb_array_elements(p_items) loop
    v_nome := regexp_replace(btrim(coalesce(item->>'nome', '')), '\s+', ' ', 'g');
    select c.id into v_exist_id
      from public.carriers c
     where c.organization_id = org
       and lower(c.nome) = lower(v_nome)
     limit 1;

    if v_exist_id is not null then
      perform private.carriers_upsert((item - 'id') || jsonb_build_object('id', v_exist_id::text));
      v_atualizadas := v_atualizadas + 1;
    else
      perform private.carriers_upsert(item - 'id');
      v_importadas := v_importadas + 1;
    end if;
  end loop;

  insert into public.audit_events (organization_id, author_id, action, target, details)
  values (
    org,
    auth.uid(),
    'carriers.import',
    'carriers',
    jsonb_build_object('imported', v_importadas, 'updated', v_atualizadas)
  );

  return jsonb_build_object('imported', v_importadas, 'updated', v_atualizadas);
end $$;

-- Linha do tempo comprovada de um pedido na Expedição
create or replace function private.expedicao_historico_pedido(
  p_fonte uuid,
  p_loja text,
  p_pedido text
) returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  org uuid := private.require_permission('shipping.manage');
  v_data_pedido date;
  v_em_sep timestamptz;
  v_codigo text;
  v_cliente text;
  v_versoes jsonb;
  v_exp jsonb;
  v_conf jsonb;
  v_obs jsonb;
begin
  if p_fonte is null or nullif(btrim(coalesce(p_loja, '')), '') is null
     or nullif(btrim(coalesce(p_pedido, '')), '') is null then
    raise exception 'Parâmetros do pedido obrigatórios.' using errcode = '22023';
  end if;

  select
    min((v.payload->>'sale_date')::date),
    min(v.observed_at) filter (where v.payload->>'status' = 'separating'),
    max(nullif(btrim(coalesce(v.payload->>'document_code', '')), '')),
    max(nullif(btrim(coalesce(v.payload->>'customer_name', v.payload->>'nome_cliente', '')), ''))
    into v_data_pedido, v_em_sep, v_codigo, v_cliente
    from public.sales_line_versions v
   where v.organization_id = org
     and v.source_id = p_fonte
     and v.store_id = p_loja
     and v.document_id = p_pedido;

  select coalesce(
           jsonb_agg(
             jsonb_build_object(
               'status', t.status,
               'primeira_observacao', t.primeira_obs,
               'ultima_observacao', t.ultima_obs
             )
             order by t.primeira_obs
           ),
           '[]'::jsonb
         )
    into v_versoes
    from (
      select
        v.payload->>'status' as status,
        min(v.observed_at) as primeira_obs,
        max(v.observed_at) as ultima_obs
        from public.sales_line_versions v
       where v.organization_id = org
         and v.source_id = p_fonte
         and v.store_id = p_loja
         and v.document_id = p_pedido
         and nullif(v.payload->>'status', '') is not null
       group by v.payload->>'status'
    ) t;

  select jsonb_build_object(
           'separado_em', e.separado_em,
           'despachado_em', e.despachado_em,
           'envio', e.envio,
           'detalhe', e.detalhe,
           'observacao', e.observacao
         )
    into v_exp
    from private.expedicoes e
   where e.organization_id = org
     and e.source_id = p_fonte
     and e.loja = p_loja
     and e.pedido = p_pedido;

  select jsonb_build_object(
           'atualizado_em', c.atualizado_em,
           'itens_esperados', coalesce((select sum((val->>'qtd')::numeric) from jsonb_each(c.itens) as t(k, val)), 0),
           'itens_conferidos', coalesce((select sum((val)::numeric) from jsonb_each_text(c.valores) as t(k, val) where val ~ '^[0-9]+(\.[0-9]+)?$'), 0)
         )
    into v_conf
    from private.conferencia_itens c
   where c.organization_id = org
     and c.source_id = p_fonte
     and c.loja = p_loja
     and c.pedido = p_pedido;

  select jsonb_build_object(
           'observacao', o.observacao,
           'atualizado_em', o.atualizado_em
         )
    into v_obs
    from private.expedicao_observacoes o
   where o.organization_id = org
     and o.source_id = p_fonte
     and o.loja = p_loja
     and o.pedido = p_pedido;

  return jsonb_build_object(
    'pedido', p_pedido,
    'pedido_codigo', coalesce(v_codigo, p_pedido),
    'cliente', v_cliente,
    'data_pedido', v_data_pedido,
    'prazo_data', case when v_data_pedido is not null then private.expedicao_limite(v_data_pedido) else null end,
    'em_separacao_em', v_em_sep,
    'status_observados', v_versoes,
    'conferencia', v_conf,
    'expedicao', v_exp,
    'ocorrencia', v_obs
  );
end $$;

-- Divergências reais de conferência na fila ativa
create or replace function private.expedicao_divergencias()
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  org uuid := private.require_permission('shipping.manage');
  resultado jsonb;
begin
  select coalesce(jsonb_agg(to_jsonb(t)), '[]'::jsonb)
    into resultado
    from (
      select
        p.source_id,
        p.loja,
        p.pedido,
        p.data_pedido,
        c.atualizado_em,
        coalesce((select sum((val->>'qtd')::numeric) from jsonb_each(c.itens) as x(k, val)), 0) as esperado_qtd,
        coalesce((select sum((val)::numeric) from jsonb_each_text(c.valores) as y(k, val) where val ~ '^[0-9]+(\.[0-9]+)?$'), 0) as conferido_qtd,
        o.observacao
        from private.pedidos_separacao p
        join private.conferencia_itens c
          on c.organization_id = p.organization_id
         and c.source_id = p.source_id
         and c.loja = p.loja
         and c.pedido = p.pedido
        left join private.expedicoes e
          on e.organization_id = p.organization_id
         and e.source_id = p.source_id
         and e.loja = p.loja
         and e.pedido = p.pedido
        left join private.expedicao_observacoes o
          on o.organization_id = p.organization_id
         and o.source_id = p.source_id
         and o.loja = p.loja
         and o.pedido = p.pedido
       where p.organization_id = org
         and e.despachado_em is null
         and coalesce((select sum((val)::numeric) from jsonb_each_text(c.valores) as y(k, val) where val ~ '^[0-9]+(\.[0-9]+)?$'), 0)
             <> coalesce((select sum((val->>'qtd')::numeric) from jsonb_each(c.itens) as x(k, val)), 0)
       order by c.atualizado_em desc
       limit 100
    ) t;

  return resultado;
end $$;

-- Wrappers públicos
create or replace function public.carriers_list()
returns jsonb language sql stable set search_path = '' as $$
  select private.carriers_list()
$$;

create or replace function public.carriers_upsert(p_item jsonb)
returns jsonb language sql set search_path = '' as $$
  select private.carriers_upsert(p_item)
$$;

create or replace function public.carriers_delete(p_id uuid)
returns boolean language sql set search_path = '' as $$
  select private.carriers_delete(p_id)
$$;

create or replace function public.carriers_import(p_items jsonb)
returns jsonb language sql set search_path = '' as $$
  select private.carriers_import(p_items)
$$;

create or replace function public.expedicao_historico_pedido(
  p_fonte uuid,
  p_loja text,
  p_pedido text
) returns jsonb language sql stable set search_path = '' as $$
  select private.expedicao_historico_pedido(p_fonte, p_loja, p_pedido)
$$;

create or replace function public.expedicao_divergencias()
returns jsonb language sql stable set search_path = '' as $$
  select private.expedicao_divergencias()
$$;

-- Permissões explícitas: anon revogado; authenticated liberado em public.* e private.* (validado via require_permission)
revoke all on function private.carriers_require_read() from public, anon, authenticated, service_role;
revoke all on function private.carriers_list() from public, anon, authenticated, service_role;
revoke all on function private.carriers_upsert(jsonb) from public, anon, authenticated, service_role;
revoke all on function private.carriers_delete(uuid) from public, anon, authenticated, service_role;
revoke all on function private.carriers_import(jsonb) from public, anon, authenticated, service_role;
revoke all on function private.expedicao_historico_pedido(uuid, text, text) from public, anon, authenticated, service_role;
revoke all on function private.expedicao_divergencias() from public, anon, authenticated, service_role;

revoke all on function public.carriers_list() from public, anon, authenticated, service_role;
revoke all on function public.carriers_upsert(jsonb) from public, anon, authenticated, service_role;
revoke all on function public.carriers_delete(uuid) from public, anon, authenticated, service_role;
revoke all on function public.carriers_import(jsonb) from public, anon, authenticated, service_role;
revoke all on function public.expedicao_historico_pedido(uuid, text, text) from public, anon, authenticated, service_role;
revoke all on function public.expedicao_divergencias() from public, anon, authenticated, service_role;

grant execute on function private.carriers_list() to authenticated;
grant execute on function private.carriers_upsert(jsonb) to authenticated;
grant execute on function private.carriers_delete(uuid) to authenticated;
grant execute on function private.carriers_import(jsonb) to authenticated;
grant execute on function private.expedicao_historico_pedido(uuid, text, text) to authenticated;
grant execute on function private.expedicao_divergencias() to authenticated;

grant execute on function public.carriers_list() to authenticated;
grant execute on function public.carriers_upsert(jsonb) to authenticated;
grant execute on function public.carriers_delete(uuid) to authenticated;
grant execute on function public.carriers_import(jsonb) to authenticated;
grant execute on function public.expedicao_historico_pedido(uuid, text, text) to authenticated;
grant execute on function public.expedicao_divergencias() to authenticated;

notify pgrst, 'reload schema';
