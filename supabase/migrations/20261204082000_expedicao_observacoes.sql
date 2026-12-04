begin;
create table private.expedicao_observacoes (
 organization_id uuid not null,source_id uuid not null,loja text not null,pedido text not null,
 registrado_por uuid not null,registrado_em timestamptz not null default now(),
 observacao text not null check(length(btrim(observacao)) between 1 and 500),
 primary key(organization_id,source_id,loja,pedido),
 foreign key(organization_id,source_id) references public.integration_sources(organization_id,id)
);
alter table private.expedicao_observacoes enable row level security;
revoke all on private.expedicao_observacoes from public,anon,authenticated,service_role;

create function public.expedicao_justificar(p_fonte uuid,p_loja text,p_pedido text,p_observacao text)
returns boolean language plpgsql security definer set search_path='' as $$
declare org uuid:=private.require_permission('shipping.manage');
begin
 perform pg_advisory_xact_lock(hashtextextended(org::text,13));
 if not exists(select 1 from private.pedidos_separacao p left join private.expedicoes e
 using(organization_id,source_id,loja,pedido) where p.organization_id=org and p.source_id=p_fonte and p.loja=p_loja
 and p.pedido=p_pedido and e.despachado_em is null and (now() at time zone 'America/Fortaleza')::date >=
 private.expedicao_limite(private.expedicao_limite(p.data_pedido))) then raise exception 'Pedido fora da fila de atraso.'; end if;
 insert into private.expedicao_observacoes values(org,p_fonte,p_loja,p_pedido,auth.uid(),now(),btrim(p_observacao))
 on conflict(organization_id,source_id,loja,pedido) do update set registrado_por=excluded.registrado_por,
 registrado_em=excluded.registrado_em, observacao=excluded.observacao;
 return true;
end $$;

create function public.expedicao_fila(p_offset integer,p_atrasados boolean default false) returns jsonb
language plpgsql stable security definer set search_path='' as $$
declare org uuid:=private.require_permission('shipping.manage'); resultado jsonb;
begin
 if p_offset is null or p_offset<0 then raise exception 'Página inválida'; end if;
 select coalesce(jsonb_agg(to_jsonb(t)),'[]') into resultado from (
 select p.source_id,p.loja,p.pedido,p.data_pedido,e.separado_em,j.observacao,
 (now() at time zone 'America/Fortaleza')::date>=private.expedicao_limite(private.expedicao_limite(p.data_pedido)) atrasado
 from private.pedidos_separacao p left join private.expedicoes e using(organization_id,source_id,loja,pedido)
 left join private.expedicao_observacoes j using(organization_id,source_id,loja,pedido)
 where p.organization_id=org and e.despachado_em is null and (not p_atrasados or
 (now() at time zone 'America/Fortaleza')::date>=private.expedicao_limite(private.expedicao_limite(p.data_pedido)))
 order by p.data_pedido,p.source_id,p.loja,p.pedido limit 50 offset p_offset) t;
 return resultado;
end $$;
revoke all on function public.expedicao_fila(integer,boolean),public.expedicao_justificar(uuid,text,text,text) from public,anon,service_role;
grant execute on function public.expedicao_fila(integer,boolean),public.expedicao_justificar(uuid,text,text,text) to authenticated;
commit;
