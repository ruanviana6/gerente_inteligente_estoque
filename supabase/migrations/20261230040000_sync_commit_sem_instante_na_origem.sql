-- A API do GestãoClick não informa source_updated_at nas linhas de venda. Com a regra
-- anterior, qualquer linha alterada (ex.: em andamento -> em separação -> concretizada,
-- ou inclusão de document_code) fazia o commit falhar com 22023 e o worker nunca
-- avançava depois da primeira carga.
--
-- Nova regra: quando as DUAS versões trazem source_updated_at, a comparação continua
-- estrita (uma extração velha não ressuscita dado mais novo). Quando falta o instante
-- em qualquer lado, aceita-se a nova leitura somente se a execução começou DEPOIS da
-- versão atual ter sido observada. Execuções sobrepostas já são serializadas por
-- concurrency do worker e advisory lock; uma execução iniciada antes da versão atual
-- continua recusada.
create or replace function private.sync_commit_core(
  p_org uuid, p_actor uuid, p_run_id uuid, p_claim_token uuid, p_coverage_confirmed boolean default false
) returns jsonb
language plpgsql
security definer
set search_path = ''
as $function$
declare r public.sync_runs; row record; old jsonb; old_observed timestamptz; v bigint; changed integer:=0; reconciled_rows integer; reconciled_quantity numeric; org uuid:=p_org;
begin
  select * into r from public.sync_runs where id=p_run_id and organization_id=org for update;
  if found and r.status='completed' and r.claim_token=p_claim_token then return private.sync_run_payload(r); end if;
  r:=private.sync_lock_run_core(p_org,p_actor,p_run_id,p_claim_token);
  if r.status<>'previewed' then raise exception 'Confira a pré-visualização antes de confirmar.' using errcode='22023'; end if;
  perform pg_advisory_xact_lock(hashtextextended(org::text,13));
  if (select count(*) from public.sales_lines_current where organization_id=org)+r.row_count>100000
    or (select count(*) from public.sales_line_versions where organization_id=org)+r.row_count>200000 then
    raise exception 'Limite analítico conservador atingido. Confira o armazenamento.' using errcode='54000'; end if;
  for row in select * from public.sync_staging where run_id=r.id order by document_id,line_id loop
    old:=null; old_observed:=null;
    select v.payload, v.observed_at into old, old_observed from public.sales_lines_current c join public.sales_line_versions v on v.id=c.version_id
      where c.organization_id=org and c.source_id=r.source_id and c.store_id=r.store_id
        and c.document_id=row.document_id and c.line_id=row.line_id;
    if old is not null and old=row.payload then continue; end if;
    if old is not null then
      if old->>'source_updated_at' is not null and row.payload->>'source_updated_at' is not null then
        if (row.payload->>'source_updated_at')::timestamptz<=(old->>'source_updated_at')::timestamptz then
          raise exception 'Versão alterada sem instante posterior comprovado. Reconcilie a origem.' using errcode='22023'; end if;
      elsif old_observed is not null and r.created_at<=old_observed then
        -- Sem horário comparável na origem: só uma leitura iniciada depois da versão atual substitui.
        raise exception 'Versão alterada sem instante posterior comprovado. Reconcilie a origem.' using errcode='22023'; end if;
    end if;
    insert into public.sales_line_versions(organization_id,source_id,store_id,document_id,line_id,run_id,payload)
      values(org,r.source_id,r.store_id,row.document_id,row.line_id,r.id,row.payload) returning id into v;
    insert into public.sales_lines_current values(org,r.source_id,r.store_id,row.document_id,row.line_id,v)
      on conflict(organization_id,source_id,store_id,document_id,line_id) do update set version_id=excluded.version_id;
    changed:=changed+1;
  end loop;
  if p_coverage_confirmed is true then
    select count(*),coalesce(sum(case when v.payload->>'status' in ('separating','completed') then
      (v.payload->>'quantity')::numeric-(v.payload->>'returned_quantity')::numeric else 0 end),0)
      into reconciled_rows,reconciled_quantity
      from public.sales_lines_current c join public.sales_line_versions v on v.id=c.version_id
      where c.organization_id=org and c.source_id=r.source_id and c.store_id=r.store_id
        and (v.payload->>'sale_date')::date between r.period_start and r.period_end;
    if reconciled_rows<>r.expected_rows or reconciled_quantity<>r.expected_quantity then
      raise exception 'A cópia consolidada não reconcilia com o período completo. Confira linhas ausentes e cancelamentos explícitos na origem.'
        using errcode='22023';
    end if;
  end if;
  update public.sync_runs set status='completed',changed_rows=changed,coverage_confirmed=coalesce(p_coverage_confirmed,false),
    finished_at=now() where id=r.id returning * into r;
  delete from public.sync_staging where run_id=r.id;
  insert into public.audit_events(organization_id,author_id,action,target,details)
    values(org,p_actor,'integrations.sync',r.id::text,jsonb_build_object('rows',r.row_count,'changed',changed));
  return private.sync_run_payload(r);
end $function$;

notify pgrst, 'reload schema';
