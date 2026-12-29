-- A fila agrupa store_id e document_id. Requer sincronização completa por pedido.
begin;
create table private.conferencia_itens (
 organization_id uuid not null, source_id uuid not null, loja text not null, pedido text not null,
 itens jsonb not null, valores jsonb not null, revisao uuid not null default gen_random_uuid(),
 autor uuid not null, atualizado_em timestamptz not null default now(),
 primary key (organization_id,source_id,loja,pedido)
);
alter table private.conferencia_itens enable row level security;
revoke all on private.conferencia_itens from public, anon, authenticated;

create function private.expedicao_itens(p_fonte uuid,p_loja text,p_pedido text,
 p_revisao text default null,p_valores jsonb default null) returns jsonb
language plpgsql security definer set search_path='' as $$
declare
 org uuid:=private.require_permission('shipping.manage');
 anterior private.conferencia_itens%rowtype;
 atual jsonb; marca text; mudou boolean; salvos jsonb; dia date;
 carga public.sync_runs%rowtype; ultima timestamptz; meta jsonb;
begin
 perform pg_advisory_xact_lock(hashtextextended(org::text,13));
 -- A view agregada não permite FOR SHARE. A trava acima é a mesma da sincronização.
 select data_pedido into dia from private.pedidos_separacao
 where organization_id=org and source_id=p_fonte and loja=p_loja and pedido=p_pedido;
 if not found or exists(select 1 from private.expedicoes where organization_id=org
   and source_id=p_fonte and loja=p_loja and pedido=p_pedido and despachado_em is not null)
 then raise exception 'Pedido fora da fila'; end if;

 -- Uma prévia que falha na confirmação continua como previewed.
 -- Descartá-la também não comprova a integridade da cópia anterior.
 select * into carga from public.sync_runs
 where organization_id=org and source_id=p_fonte and store_id=p_loja
   and dia between period_start and period_end
 order by (status in ('staging','previewed')) desc, created_at desc, id desc limit 1;
 select max(finished_at) into ultima from public.sync_runs
 where organization_id=org and source_id=p_fonte and store_id=p_loja
   and dia between period_start and period_end and status='completed' and coverage_confirmed;
 meta:=jsonb_build_object('ultima_carga',ultima,'situacao',coalesce(carga.status,'ausente'));
 if carga.status is distinct from 'completed' or carga.coverage_confirmed is not true
    or carga.finished_at is null then
   if p_valores is not null then raise exception 'Sincronização pendente ou sem cobertura'; end if;
   return meta || jsonb_build_object('bloqueado',true);
 end if;

 with linhas as (
   select c.line_id, c.version_id, v.payload->>'sku' sku, v.payload->>'status' estado,
     (v.payload->>'quantity')::numeric qtd, (v.payload->>'returned_quantity')::numeric devolvida,
     (v.payload->>'sale_date')::date data_venda
   from public.sales_lines_current c left join public.sales_line_versions v
     on v.id=c.version_id and v.organization_id=c.organization_id and v.source_id=c.source_id
     and v.store_id=c.store_id and v.document_id=c.document_id and v.line_id=c.line_id
   where c.organization_id=org and c.source_id=p_fonte and c.store_id=p_loja and c.document_id=p_pedido
   order by c.line_id for share of c
 )
 select jsonb_object_agg(line_id,jsonb_build_object('sku',sku,'qtd',qtd::bigint,'versao',version_id))
 into atual from linhas
 having bool_and((estado='separating' and data_venda=dia and devolvida=0 and qtd between 1 and 9007199254740991
   and qtd=trunc(qtd) and btrim(sku)<>'' and btrim(line_id)<>'') is true);
 if atual is null then
   if p_valores is not null then raise exception 'Revise os itens'; end if;
   return meta;
 end if;
 select * into anterior from private.conferencia_itens
 where organization_id=org and source_id=p_fonte and loja=p_loja and pedido=p_pedido;
 -- Nunca substituir a conferência por um conjunto reduzido ou com produto trocado.
 -- Mesmo antes da primeira gravação, uma linha histórica ausente exige reconciliação.
 if exists (
   select 1 from public.sales_line_versions h
   where h.organization_id=org and h.source_id=p_fonte and h.store_id=p_loja
     and h.document_id=p_pedido and not (atual ? h.line_id)
 ) or (anterior.revisao is not null and exists (
   select 1 from jsonb_each(anterior.itens) a full join jsonb_each(atual) b using(key)
   where (a.value - 'versao') is distinct from (b.value - 'versao')
 )) then
   if p_valores is not null then raise exception 'Itens divergentes. Reconcilie o pedido.'; end if;
   return meta || jsonb_build_object('divergencia',true);
 end if;
 mudou:=anterior.revisao is not null and anterior.itens<>atual;
 salvos:=case when mudou then '{}'::jsonb else coalesce(anterior.valores,'{}') end;
 marca:=md5(jsonb_build_array(atual,anterior.revisao,carga.id)::text);
 if p_valores is not null then
   if p_revisao is distinct from marca or jsonb_typeof(p_valores)<>'object'
      or exists(select from jsonb_each(atual) a full join jsonb_each(p_valores) b using(key)
        where a.value is null or b.value is null or jsonb_typeof(b.value)<>'number'
        or b.value::text !~ '^[0-9]+$' or b.value > (a.value->'qtd'))
   then raise exception 'Confira as quantidades ou recarregue o pedido'; end if;
   insert into private.conferencia_itens(organization_id,source_id,loja,pedido,itens,valores,autor)
    values(org,p_fonte,p_loja,p_pedido,atual,p_valores,auth.uid())
    on conflict (organization_id,source_id,loja,pedido) do update set itens=excluded.itens,
      valores=excluded.valores,revisao=gen_random_uuid(),autor=excluded.autor,atualizado_em=now();
   return jsonb_build_object('salvo',true);
 end if;
 return meta || jsonb_build_object('itens',atual,'salvos',salvos,'revisao',marca,'mudou',mudou);
end $$;
revoke all on function private.expedicao_itens(uuid,text,text,text,jsonb) from public,anon;
grant execute on function private.expedicao_itens(uuid,text,text,text,jsonb) to authenticated;

create function public.expedicao_itens(p_fonte uuid,p_loja text,p_pedido text,
 p_revisao text default null,p_valores jsonb default null) returns jsonb
language sql security invoker set search_path='' as $$
 select private.expedicao_itens(p_fonte,p_loja,p_pedido,p_revisao,p_valores);
$$;
revoke all on function public.expedicao_itens(uuid,text,text,text,jsonb) from public,anon;
grant execute on function public.expedicao_itens(uuid,text,text,text,jsonb) to authenticated;

create function private.validar_conferencia() returns trigger
language plpgsql security definer set search_path='' as $$
declare dados jsonb;
begin
 if new.organization_id is distinct from private.require_permission('shipping.manage')
 then raise exception 'Organização inválida'; end if;
 dados:=private.expedicao_itens(new.source_id,new.loja,new.pedido);
 if nullif(dados->'itens','{}'::jsonb) is null or exists(
   select from jsonb_each(dados->'itens') i
   where (dados->'salvos'->i.key) is distinct from (i.value->'qtd'))
 then raise exception 'Conferência incompleta ou desatualizada'; end if;
 return new;
end $$;
revoke all on function private.validar_conferencia() from public,anon,authenticated;
create trigger exigir_conferencia before insert or update of despachado_em on private.expedicoes
 for each row execute function private.validar_conferencia();
commit;
