begin;
create table private.prioridades_painel (
 organization_id uuid primary key references public.organizations(id),
 batch_id uuid not null, revision text not null, publicado_em timestamptz not null,
 itens jsonb not null check(jsonb_typeof(itens)='array' and octet_length(itens::text)<=16384)
);
alter table private.prioridades_painel enable row level security;
revoke all on private.prioridades_painel from public,anon,authenticated,service_role;

create function public.dashboard_publicar_prioridades(p_batch uuid,p_revision text,p_summary jsonb,p_itens jsonb)
returns jsonb language plpgsql security definer set search_path='' as $$
declare org uuid:=private.require_master(); resposta jsonb; item jsonb;
begin
 if jsonb_typeof(p_itens) is distinct from 'array' or jsonb_array_length(p_itens)>20 then
 raise exception 'Lista de prioridades inválida.'; end if;
 for item in select value from jsonb_array_elements(p_itens) loop
 if not item ?& array['produto','codigo','quantidade'] or (select count(*) from jsonb_object_keys(item))<>3
 or jsonb_typeof(item->'produto') is distinct from 'string' or jsonb_typeof(item->'codigo') is distinct from 'string'
 or jsonb_typeof(item->'quantidade') is distinct from 'number' or (item->>'quantidade')::numeric<=0 then
 raise exception 'Produto ou quantidade inválida.'; end if;
 end loop;
 resposta:=private.dashboard_publish(p_batch,p_revision,p_summary);
 insert into private.prioridades_painel values(org,p_batch,p_revision,now(),p_itens)
 on conflict(organization_id) do update set batch_id=excluded.batch_id,revision=excluded.revision,
 publicado_em=excluded.publicado_em,itens=excluded.itens;
 return resposta;
end $$;

create function public.dashboard_operacional() returns jsonb language plpgsql stable security definer set search_path='' as $$
declare resultado jsonb:=private.dashboard_payload(); org uuid; itens jsonb;
begin
 if not private.has_permission('replenishment.view') or (resultado->>'stale')::boolean
 or resultado->'summary'->>'mode' is distinct from 'unclassified' then return resultado; end if;
 org:=private.require_permission('dashboard.view');
 select p.itens into itens from private.prioridades_painel p join public.dashboard_snapshots s
 using(organization_id,batch_id,revision) where p.organization_id=org and p.publicado_em=s.calculated_at;
 return resultado||jsonb_build_object('produtos_repor',itens);
end $$;

revoke all on function public.dashboard_publicar_prioridades(uuid,text,jsonb,jsonb),public.dashboard_operacional() from public,anon,service_role;
grant execute on function public.dashboard_publicar_prioridades(uuid,text,jsonb,jsonb),public.dashboard_operacional() to authenticated;
commit;
