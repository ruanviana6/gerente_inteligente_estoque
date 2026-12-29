begin;
create table private.quadro_pedidos_abertos (
 organization_id uuid not null, source_id uuid not null, store_id text not null,
 inicio date not null, fim date not null, consultado_em timestamptz not null,
 produtos jsonb not null,
 primary key(organization_id,source_id,store_id),
 foreign key(organization_id,source_id) references public.integration_sources(organization_id,id)
);
alter table private.quadro_pedidos_abertos enable row level security;
revoke all on private.quadro_pedidos_abertos from public,anon,authenticated,service_role;

create function private.pedidos_abertos_ler(p_source_id uuid,p_store_id text) returns jsonb
language plpgsql stable security definer set search_path='' as $$
declare org uuid:=private.sync_source(p_source_id,p_store_id);
begin
 perform private.require_permission('inventory.view');
 return coalesce((select jsonb_build_object('inicio',inicio,'fim',fim,'consultado_em',consultado_em,'produtos',produtos)
 from private.quadro_pedidos_abertos where organization_id=org and source_id=p_source_id and store_id=p_store_id),'{}'::jsonb);
end $$;

create function private.pedidos_abertos_salvar(p_source_id uuid,p_store_id text,p_inicio date,p_fim date,
 p_consultado_em timestamptz,p_produtos jsonb) returns boolean
language plpgsql security definer set search_path='' as $$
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
 or item->>'id' !~ '^[0-9]{1,30}$' then raise exception 'Produto inválido'; end if;
 foreach campo in array array['separacao','andamento'] loop
 if item->campo <> 'null'::jsonb and (jsonb_typeof(item->campo)<>'string' or item->>campo !~ '^[0-9]{1,18}(\.[0-9]{1,6})?$')
 then raise exception 'Quantidade inválida'; end if;
 end loop;
 end loop;
 if (select count(distinct x->>'id') from jsonb_array_elements(p_produtos) x)<>jsonb_array_length(p_produtos)
 then raise exception 'Produto duplicado'; end if;
 insert into private.quadro_pedidos_abertos as q values(org,p_source_id,p_store_id,p_inicio,p_fim,p_consultado_em,p_produtos)
 on conflict(organization_id,source_id,store_id) do update set inicio=excluded.inicio,fim=excluded.fim,
 consultado_em=excluded.consultado_em,produtos=excluded.produtos where q.consultado_em<excluded.consultado_em;
 return found;
end $$;
create function public.pedidos_abertos_ler(p_source_id uuid,p_store_id text) returns jsonb
language sql stable security invoker set search_path='' as $$select private.pedidos_abertos_ler($1,$2)$$;
create function public.pedidos_abertos_salvar(p_source_id uuid,p_store_id text,p_inicio date,p_fim date,p_consultado_em timestamptz,p_produtos jsonb) returns boolean
language sql security invoker set search_path='' as $$select private.pedidos_abertos_salvar($1,$2,$3,$4,$5,$6)$$;
revoke all on function private.pedidos_abertos_ler(uuid,text),public.pedidos_abertos_ler(uuid,text),private.pedidos_abertos_salvar(uuid,text,date,date,timestamptz,jsonb),public.pedidos_abertos_salvar(uuid,text,date,date,timestamptz,jsonb) from public,anon,authenticated,service_role;
grant execute on function private.pedidos_abertos_ler(uuid,text),public.pedidos_abertos_ler(uuid,text),private.pedidos_abertos_salvar(uuid,text,date,date,timestamptz,jsonb),public.pedidos_abertos_salvar(uuid,text,date,date,timestamptz,jsonb) to authenticated;
notify pgrst,'reload schema';
commit;
