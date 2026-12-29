-- Só revela o estado da alimentação da organização autorizada.
begin;
create function private.expedicao_origem() returns text
language plpgsql stable security definer set search_path='' as $$
declare org uuid:=private.require_permission('shipping.manage'); resultado text;
begin
 with fontes as (
   select id,stores from public.integration_sources
   where organization_id=org and active and cardinality(stores)>0
 )
 select case
   when not exists(select from fontes) then 'sem_fonte'
   when exists(select from fontes f join public.sales_lines_current c on c.source_id=f.id
       where c.organization_id=org and c.store_id=any(f.stores)) then 'com_linhas'
   when exists(select from fontes f join public.sync_runs r on r.source_id=f.id
       where r.organization_id=org and r.store_id=any(f.stores) and r.status='completed') then 'sem_linhas'
   else 'sem_carga' end into resultado;
 return resultado;
end $$;
revoke all on function private.expedicao_origem() from public,anon;
grant execute on function private.expedicao_origem() to authenticated;

create function public.expedicao_origem() returns text
language sql stable security invoker set search_path='' as $$
 select private.expedicao_origem();
$$;
revoke all on function public.expedicao_origem() from public,anon;
grant execute on function public.expedicao_origem() to authenticated;
commit;
