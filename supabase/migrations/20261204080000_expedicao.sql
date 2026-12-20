begin;
insert into public.permissions(name) values ('shipping.manage') on conflict do nothing;
create table private.expedicoes (
 organization_id uuid not null, source_id uuid not null, loja text not null, pedido text not null,
 separado_por uuid not null, separado_em timestamptz not null default now(),
 despachado_por uuid, despachado_em timestamptz, envio text, detalhe text, observacao text,
 primary key(organization_id,source_id,loja,pedido),
 foreign key(organization_id,source_id) references public.integration_sources(organization_id,id)
);
alter table private.expedicoes enable row level security;
revoke all on private.expedicoes from public,anon,authenticated,service_role;

-- Um documento entra somente se todas as linhas correntes concordam com a situação.
create view private.pedidos_separacao as
 select c.organization_id,c.source_id,c.store_id loja,c.document_id pedido,
 min((v.payload->>'sale_date')::date) data_pedido
 from public.sales_lines_current c join public.sales_line_versions v
 on v.organization_id=c.organization_id and v.id=c.version_id
 join public.integration_sources s on s.organization_id=c.organization_id and s.id=c.source_id
 where s.active and c.store_id=any(s.stores)
 group by c.organization_id,c.source_id,c.store_id,c.document_id
 having bool_and(v.payload->>'status'='separating');
revoke all on private.pedidos_separacao from public,anon,authenticated,service_role;

-- Limite até o fim do primeiro dia útil seguinte à data do pedido (Fortaleza).
create function private.expedicao_limite(d date) returns date language sql immutable strict
set search_path='' as $$select d + case extract(isodow from d) when 5 then 3 when 6 then 2 else 1 end$$;

create function public.expedicao_listar(p_historico boolean,p_offset integer default 0) returns jsonb
language plpgsql stable security definer set search_path='' as $$
declare org uuid:=private.require_permission('shipping.manage'); resultado jsonb;
begin
 if p_offset is null or p_offset<0 then raise exception 'Página inválida'; end if;
 if p_historico then
 select coalesce(jsonb_agg(to_jsonb(t)),'[]') into resultado from (
 select e.loja,e.pedido,e.despachado_em,u.display_name responsavel,e.envio,e.detalhe,e.observacao
 from private.expedicoes e left join public.app_users u on u.user_id=e.despachado_por and u.organization_id=org
 where e.organization_id=org and e.despachado_em is not null order by e.despachado_em desc,e.source_id,e.loja,e.pedido limit 50 offset p_offset) t;
 else
 select coalesce(jsonb_agg(to_jsonb(t)),'[]') into resultado from (
 select p.source_id,p.loja,p.pedido,p.data_pedido,e.separado_em,
 (now() at time zone 'America/Fortaleza')::date>=private.expedicao_limite(private.expedicao_limite(p.data_pedido)) atrasado
 from private.pedidos_separacao p left join private.expedicoes e using(organization_id,source_id,loja,pedido)
 where p.organization_id=org and e.despachado_em is null order by p.data_pedido,p.source_id,p.loja,p.pedido limit 50 offset p_offset) t;
 end if;
 return resultado;
end $$;

create function public.expedicao_registrar(p_fonte uuid,p_loja text,p_pedido text,p_acao text,
 p_envio text default null,p_detalhe text default null,p_observacao text default null) returns boolean
language plpgsql security definer set search_path='' as $$
declare org uuid:=private.require_permission('shipping.manage'); dia date;
begin
 perform pg_advisory_xact_lock(hashtextextended(org::text,13));
 select data_pedido into dia from private.pedidos_separacao where organization_id=org and source_id=p_fonte and loja=p_loja and pedido=p_pedido;
 if not found then raise exception 'Pedido fora da fila atual.'; end if;
 if p_acao='separar' then
 insert into private.expedicoes(organization_id,source_id,loja,pedido,separado_por)
 values(org,p_fonte,p_loja,p_pedido,auth.uid()) on conflict do nothing;
 elsif p_acao='despachar' then
 if p_envio is null or p_envio not in ('Correios','Entrega','Retirada','Excursão','Presencial')
 or (p_envio in ('Retirada','Excursão') and nullif(btrim(p_detalhe),'') is null)
 or length(p_detalhe)>120 or length(p_observacao)>500
 or ((now() at time zone 'America/Fortaleza')::date>=private.expedicao_limite(private.expedicao_limite(dia))
 and nullif(btrim(p_observacao),'') is null) then raise exception 'Confira envio, detalhe e justificativa do atraso.'; end if;
 update private.expedicoes set despachado_por=auth.uid(),despachado_em=now(),envio=p_envio,
 detalhe=case when p_envio in ('Retirada','Excursão') then btrim(p_detalhe) end,observacao=nullif(btrim(p_observacao),'')
 where organization_id=org and source_id=p_fonte and loja=p_loja and pedido=p_pedido and despachado_em is null;
 else raise exception 'Etapa inválida'; end if;
 if not found then raise exception 'Etapa já registrada ou pedido ainda não separado.'; end if;
 return true;
end $$;
revoke all on function public.expedicao_listar(boolean,integer),public.expedicao_registrar(uuid,text,text,text,text,text,text) from public,anon,service_role;
grant execute on function public.expedicao_listar(boolean,integer),public.expedicao_registrar(uuid,text,text,text,text,text,text) to authenticated;
commit;
