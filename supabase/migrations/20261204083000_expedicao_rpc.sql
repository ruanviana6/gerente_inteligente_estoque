begin;
alter function public.expedicao_listar(boolean,integer) set schema private;
create function public.expedicao_listar(p_historico boolean,p_offset integer default 0) returns jsonb
language sql stable security invoker set search_path='' as $$
 select private.expedicao_listar(p_historico,p_offset);
$$;
revoke all on function public.expedicao_listar(boolean,integer) from public,anon,service_role;
grant execute on function public.expedicao_listar(boolean,integer) to authenticated;

alter function public.expedicao_registrar(uuid,text,text,text,text,text,text) set schema private;
create function public.expedicao_registrar(p_fonte uuid,p_loja text,p_pedido text,p_acao text,p_envio text default null,p_detalhe text default null,p_observacao text default null) returns boolean
language sql security invoker set search_path='' as $$
 select private.expedicao_registrar(p_fonte,p_loja,p_pedido,p_acao,p_envio,p_detalhe,p_observacao);
$$;
revoke all on function public.expedicao_registrar(uuid,text,text,text,text,text,text) from public,anon,service_role;
grant execute on function public.expedicao_registrar(uuid,text,text,text,text,text,text) to authenticated;

alter function public.dashboard_publicar_prioridades(uuid,text,jsonb,jsonb) set schema private;
create function public.dashboard_publicar_prioridades(p_batch uuid,p_revision text,p_summary jsonb,p_itens jsonb) returns jsonb
language sql security invoker set search_path='' as $$
 select private.dashboard_publicar_prioridades(p_batch,p_revision,p_summary,p_itens);
$$;
revoke all on function public.dashboard_publicar_prioridades(uuid,text,jsonb,jsonb) from public,anon,service_role;
grant execute on function public.dashboard_publicar_prioridades(uuid,text,jsonb,jsonb) to authenticated;

alter function public.dashboard_operacional() set schema private;
create function public.dashboard_operacional() returns jsonb
language sql stable security invoker set search_path='' as $$
 select private.dashboard_operacional();
$$;
revoke all on function public.dashboard_operacional() from public,anon,service_role;
grant execute on function public.dashboard_operacional() to authenticated;

alter function public.expedicao_justificar(uuid,text,text,text) set schema private;
create function public.expedicao_justificar(p_fonte uuid,p_loja text,p_pedido text,p_observacao text) returns boolean
language sql security invoker set search_path='' as $$
 select private.expedicao_justificar(p_fonte,p_loja,p_pedido,p_observacao);
$$;
revoke all on function public.expedicao_justificar(uuid,text,text,text) from public,anon,service_role;
grant execute on function public.expedicao_justificar(uuid,text,text,text) to authenticated;

alter function public.expedicao_fila(integer,boolean) set schema private;
create function public.expedicao_fila(p_offset integer,p_atrasados boolean default false) returns jsonb
language sql stable security invoker set search_path='' as $$
 select private.expedicao_fila(p_offset,p_atrasados);
$$;
revoke all on function public.expedicao_fila(integer,boolean) from public,anon,service_role;
grant execute on function public.expedicao_fila(integer,boolean) to authenticated;

commit;
