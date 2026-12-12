-- Executar com psql -X -v ON_ERROR_STOP=1 -f tests/sql/conferencia_regressao.sql
-- Exclusivamente em banco PostgreSQL vazio e descartável, com permissão de criar papéis.
create schema private;
create schema auth;
create role authenticated;
create role anon;
grant usage on schema private to authenticated;
create function auth.uid() returns uuid language sql as $$select 'aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'::uuid$$;
create function private.require_permission(text) returns uuid language plpgsql as $$
begin
 if $1 is distinct from 'shipping.manage' or current_setting('teste.papel',true)='negado' then
   raise insufficient_privilege;
 end if;
 if current_setting('teste.papel',true)='outra_org' then
   return 'bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb'::uuid;
 end if;
 return auth.uid();
end $$;
create table private.expedicoes(organization_id uuid,source_id uuid,loja text,pedido text,despachado_em timestamptz);
create table public.sync_runs(id uuid default gen_random_uuid(),organization_id uuid,source_id uuid,
 store_id text,period_start date,period_end date,status text,coverage_confirmed boolean,
 created_at timestamptz,finished_at timestamptz);
insert into public.sync_runs values(default,auth.uid(),auth.uid(),'L',current_date,current_date,
 'completed',true,now()-interval '2 hours',now()-interval '1 hour');
create table integration_sources(organization_id uuid,id uuid,active boolean,stores text[]);
create table sales_lines_current(organization_id uuid,source_id uuid,store_id text,document_id text,line_id text,version_id int);
create table sales_line_versions as select *,version_id as id,'{}'::jsonb payload from sales_lines_current;
create view private.pedidos_separacao as
 select c.organization_id,c.source_id,c.store_id loja,c.document_id pedido,min((v.payload->>'sale_date')::date) data_pedido
 from sales_lines_current c join sales_line_versions v on v.organization_id=c.organization_id and v.id=c.version_id
 join integration_sources s on s.organization_id=c.organization_id and s.id=c.source_id
 where s.active and c.store_id=any(s.stores)
 group by c.organization_id,c.source_id,c.store_id,c.document_id
 having bool_and(v.payload->>'status'='separating');
insert into integration_sources values(auth.uid(),auth.uid(),true,array['L']);
insert into sales_lines_current select auth.uid(),auth.uid(),'L','P',n::text,n from generate_series(1,2) n;
insert into sales_line_versions select *,version_id,jsonb_build_object('sku','ABC','quantity',3,
 'returned_quantity',0,'sale_date',current_date,'status','separating') from sales_lines_current;

\ir ../../supabase/migrations/20261212000100_conferencia_itens.sql
\ir ../../supabase/migrations/20261212000200_expedicao_origem.sql

-- Os dois pontos de entrada públicos usam as permissões do chamador.
do $$
begin
 if exists(select from pg_proc where pronamespace='public'::regnamespace and prosecdef)
 then raise exception 'Função pública privilegiada'; end if;
end $$;

set role anon;
do $$
begin
 begin
   perform public.expedicao_origem();
   raise exception 'Acesso anônimo à origem';
 exception when insufficient_privilege then null; end;
 begin
   perform public.expedicao_itens(null,'L','P');
   raise exception 'Acesso anônimo aos itens';
 exception when insufficient_privilege then null; end;
end $$;
reset role;

set role authenticated;
set teste.papel='negado';
do $$
begin
 begin
   perform public.expedicao_origem();
   raise exception 'Origem sem permissão';
 exception when insufficient_privilege then null; end;
 begin
   perform public.expedicao_itens(null,'L','P');
   raise exception 'Itens sem permissão';
 exception when insufficient_privilege then null; end;
end $$;
set teste.papel='outra_org';
do $$
begin
 if public.expedicao_origem()<>'sem_fonte' then raise exception 'Origem de outra organização'; end if;
 begin
   perform public.expedicao_itens('aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa','L','P');
   raise exception 'Pedido de outra organização';
 exception when raise_exception then
   if sqlerrm <> 'Pedido fora da fila' then raise; end if;
 end;
end $$;
set teste.papel='operador';
do $$
declare u uuid:='aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'; d jsonb;
begin
 if public.expedicao_origem()<>'com_linhas' then raise exception 'Origem inacessível'; end if;
 d:=public.expedicao_itens(u,'L','P');
 perform public.expedicao_itens(u,'L','P',d->>'revisao','{"1":1,"2":0}');
 if public.expedicao_itens(u,'L','P')->'salvos' is distinct from '{"1":1,"2":0}'::jsonb
 then raise exception 'Gravação autorizada falhou'; end if;
 begin
   perform 1 from private.conferencia_itens;
   raise exception 'Leitura direta da tabela';
 exception when insufficient_privilege then null; end;
end $$;
reset role;
-- Isola o caso sem conferência prévia da regressão de sincronização.
delete from private.conferencia_itens;

do $$
declare u uuid:=auth.uid(); r text; d jsonb;
begin
 delete from sales_lines_current where line_id='2';
 d:=public.expedicao_itens(u,'L','P');
 if d->>'divergencia' is distinct from 'true' then raise exception 'Histórico ignorado'; end if;
 insert into sales_lines_current values(u,u,'L','P','2',2);
 r:=public.expedicao_itens(u,'L','P')->>'revisao';
 perform public.expedicao_itens(u,'L','P',r,'{"1":2,"2":3}');
 d:=public.expedicao_itens(u,'L','P');
 if d->'salvos' is distinct from '{"1":2,"2":3}'::jsonb then raise exception 'Parcial perdida'; end if;
 perform public.expedicao_itens(u,'L','P',d->>'revisao','{"1":3,"2":3}');
 insert into private.expedicoes values(u,u,'L','P',null);
 -- Outras lojas, organizações, fontes e datas não devem travar este pedido.
 insert into public.sync_runs(organization_id,source_id,store_id,period_start,period_end,status,created_at)
 values (u,u,'B',current_date,current_date,'previewed',now()),
        (gen_random_uuid(),u,'L',current_date,current_date,'previewed',now()),
        (u,gen_random_uuid(),'L',current_date,current_date,'previewed',now()),
        (u,u,'L',current_date-1,current_date-1,'previewed',now());
 if public.expedicao_itens(u,'L','P')->>'situacao' is distinct from 'completed' then
   raise exception 'Bloqueio fora do escopo'; end if;
 insert into public.sync_runs values(default,u,u,'L',current_date,current_date,'previewed',false,now(),null);
 d:=public.expedicao_itens(u,'L','P');
 if d->>'bloqueado' is distinct from 'true' or d->>'ultima_carga' is null then
   raise exception 'Prévia pendente ignorada'; end if;
 begin
   update private.expedicoes set despachado_em=now();
   raise exception 'Despacho indevido com prévia pendente';
 exception when raise_exception then
   if sqlerrm <> 'Conferência incompleta ou desatualizada' then raise; end if;
 end;
 update public.sync_runs set status='interrupted' where status='previewed' and store_id='L'
   and source_id=u and organization_id=u and period_start=current_date;
 if public.expedicao_itens(u,'L','P')->>'bloqueado' is distinct from 'true' then
   raise exception 'Interrupção liberou o despacho'; end if;
 update public.sync_runs set status='cancelled' where status='interrupted';
 if public.expedicao_itens(u,'L','P')->>'bloqueado' is distinct from 'true' then
   raise exception 'Cancelamento liberou o despacho'; end if;
 insert into public.sync_runs values(default,u,u,'L',current_date,current_date,
   'completed',false,now()+interval '10 seconds',now()+interval '20 seconds');
 if public.expedicao_itens(u,'L','P')->>'bloqueado' is distinct from 'true' then
   raise exception 'Carga sem cobertura liberou o despacho'; end if;
 insert into public.sync_runs values(default,u,u,'L',current_date,current_date,
   'completed',true,now()+interval '1 minute',now()+interval '2 minutes');
 delete from sales_lines_current where line_id='2';
 delete from sales_line_versions where id=2;
 d:=public.expedicao_itens(u,'L','P');
 if d ? 'itens' then raise exception 'Conjunto reduzido liberado'; end if;
 begin
   perform public.expedicao_itens(u,'L','P',d->>'revisao','{"1":3}');
   raise exception 'Gravação indevida';
 exception when raise_exception then
   if sqlerrm <> 'Itens divergentes. Reconcilie o pedido.' then raise; end if;
 end;
 begin
   update private.expedicoes set despachado_em=now();
   raise exception 'Despacho indevido';
 exception when raise_exception then
   if sqlerrm <> 'Conferência incompleta ou desatualizada' then raise; end if;
 end;
 insert into sales_lines_current values(u,u,'L','P','2',3);
 insert into sales_line_versions select *,version_id,jsonb_build_object('sku','ABC','quantity',3,
   'returned_quantity',0,'sale_date',current_date,'status','separating') from sales_lines_current where line_id='2';
 d:=public.expedicao_itens(u,'L','P');
 if d->'salvos' is distinct from '{}'::jsonb then raise exception 'Revisão antiga reutilizada'; end if;
 perform public.expedicao_itens(u,'L','P',d->>'revisao','{"1":3,"2":3}');
 update private.expedicoes set despachado_em=now();
end $$;
