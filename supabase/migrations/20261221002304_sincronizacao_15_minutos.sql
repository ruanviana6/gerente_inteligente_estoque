begin;

-- Frequência fixa de 15 minutos após a carga inicial, sem intervalo configurável.
alter table private.sync_automations
  add column interval_minutes integer not null default 15
  constraint sync_automations_interval_minutes_check check (interval_minutes = 15);

-- Expõe a frequência efetiva no diagnóstico administrativo.
create or replace function private.sync_automation_payload(a private.sync_automations) returns jsonb
language sql stable security definer set search_path='' as $$
  select jsonb_build_object('automation_id',a.id,'enabled',a.enabled,'source_id',a.source_id,
    'store_id',a.store_id,'contract_hash',a.contract_hash,'history_start',a.history_start,
    'history_end',a.history_end,'interval_minutes',a.interval_minutes,'overlap_days',14,
    'phase',case when a.cursor_end is not null then 'backfill' else 'incremental' end,
    'cursor_end',a.cursor_end,'recent_through',a.recent_through,'next_due',a.next_due,'last_success',a.last_success,
    'last_error_code',a.last_error_code,'credential_configured',true,
    'running',coalesce(a.lease_until>now(),false),
    'run_count',(select count(*) from public.sync_runs where organization_id=a.organization_id),
    'max_runs',1000)
$$;

-- Nova RPC versionada: mantém a função antiga disponível durante a atualização
-- dos clientes, mas grava a frequência nova explicitamente.
create function private.sync_automation_configure_15m(p_source_id uuid,p_store_id text,p_contract_hash text,
  p_history_start date,p_history_end date,p_interval_minutes integer,p_enabled boolean,p_approved boolean,
  p_rotate_secret boolean default false) returns jsonb
language plpgsql security definer set search_path='' as $$
declare org uuid:=private.sync_source(p_source_id,p_store_id); a private.sync_automations;
  token text; changed boolean; result jsonb;
begin
  if p_contract_hash is null or p_contract_hash !~ '^[0-9a-f]{64}$' or p_history_start is null
    or p_history_end is null or p_history_end<p_history_start or p_history_end-p_history_start>731
    or p_history_end>(now() at time zone 'America/Fortaleza')::date
    or p_interval_minutes is distinct from 15
    or p_enabled is null or p_rotate_secret is null or p_approved is not true then
    raise exception 'Confira e aprove contrato, período e agendamento.' using errcode='22023';
  end if;
  perform pg_advisory_xact_lock(hashtextextended(p_source_id::text||'/'||p_store_id,99));
  select * into a from private.sync_automations
    where organization_id=org and source_id=p_source_id and store_id=p_store_id for update;
  if not found then
    token:=replace(gen_random_uuid()::text||gen_random_uuid()::text,'-','');
    insert into private.sync_automations(organization_id,source_id,store_id,approved_by,contract_hash,
      secret_hash,enabled,interval_minutes,history_start,history_end,cursor_end,rotation_end,recent_through)
    values(org,p_source_id,p_store_id,auth.uid(),p_contract_hash,
      encode(sha256(convert_to(token,'UTF8')),'hex'),p_enabled,p_interval_minutes,
      p_history_start,p_history_end,p_history_end,p_history_end,p_history_end) returning * into a;
  else
    changed:=a.contract_hash<>p_contract_hash or a.history_start<>p_history_start or a.history_end<>p_history_end;
    a.approved_by:=auth.uid();
    perform private.sync_automation_stop(a);
    if p_rotate_secret then token:=replace(gen_random_uuid()::text||gen_random_uuid()::text,'-',''); end if;
    update private.sync_automations set approved_by=auth.uid(),approved_at=now(),contract_hash=p_contract_hash,
      secret_hash=case when token is null then secret_hash else encode(sha256(convert_to(token,'UTF8')),'hex') end,
      enabled=p_enabled,interval_minutes=p_interval_minutes,history_start=p_history_start,history_end=p_history_end,
      cursor_end=case when changed then p_history_end else cursor_end end,
      rotation_end=case when changed then p_history_end else rotation_end end,
      recent_through=case when changed then p_history_end else recent_through end,
      next_due=now(),claim=null,lease_until=null,job_start=null,job_end=null,job_kind=null,
      request_key=null,run_id=null,run_claim_token=null,updated_at=now(),last_error_code=null
      where id=a.id returning * into a;
  end if;
  insert into public.audit_events(organization_id,author_id,action,target,details)
    values(org,auth.uid(),'integrations.automation.configure',a.id::text,
      jsonb_build_object('enabled',a.enabled,'rotated',p_rotate_secret,'interval_minutes',a.interval_minutes));
  result:=private.sync_automation_payload(a);
  if token is not null then result:=result||jsonb_build_object('secret',token); end if;
  return result;
end $$;

create function public.sync_automation_configure_15m(p_source_id uuid,p_store_id text,p_contract_hash text,
  p_history_start date,p_history_end date,p_interval_minutes integer,p_enabled boolean,p_approved boolean,
  p_rotate_secret boolean default false) returns jsonb
language sql security invoker set search_path='' as $$
  select private.sync_automation_configure_15m(p_source_id,p_store_id,p_contract_hash,p_history_start,p_history_end,
    p_interval_minutes,p_enabled,p_approved,p_rotate_secret)
$$;

-- Preserva a cadência conservadora da carga histórica (60 min entre blocos).
-- Depois de concluir o histórico, toda janela concluída agenda a próxima em 15 min.
create function private.sync_automation_apply_interval() returns trigger
language plpgsql set search_path='' as $$
begin
  if new.last_success is distinct from old.last_success and new.last_success is not null then
    if (old.job_kind='backfill' and old.job_start>old.history_start)
      or (old.job_kind='recent' and old.job_end<(new.last_success at time zone 'America/Fortaleza')::date) then
      new.next_due:=new.last_success+interval '60 minutes';
    else
      new.next_due:=new.last_success+make_interval(mins=>new.interval_minutes);
    end if;
  end if;
  return new;
end $$;

create trigger sync_automation_apply_interval
before update of last_success on private.sync_automations
for each row execute function private.sync_automation_apply_interval();

revoke all on function private.sync_automation_configure_15m(uuid,text,text,date,date,integer,boolean,boolean,boolean),
  public.sync_automation_configure_15m(uuid,text,text,date,date,integer,boolean,boolean,boolean),
  private.sync_automation_apply_interval()
  from public,anon,authenticated,service_role;

grant execute on function private.sync_automation_configure_15m(uuid,text,text,date,date,integer,boolean,boolean,boolean),
  public.sync_automation_configure_15m(uuid,text,text,date,date,integer,boolean,boolean,boolean)
  to authenticated;

notify pgrst,'reload schema';
commit;
