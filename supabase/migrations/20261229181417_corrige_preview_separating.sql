begin;

-- Corrige a divergência entre a reconciliação Python e a prévia SQL.
-- "separating" já entra na quantidade líquida esperada no serviço Python,
-- portanto também precisa entrar na soma validada antes de promover o lote.
-- Esta migração é aditiva e não altera dados consolidados nem o GestãoClick.
create or replace function private.sync_preview_core(
  p_org uuid,
  p_actor uuid,
  p_run_id uuid,
  p_claim_token uuid
) returns jsonb
language plpgsql
security definer
set search_path=''
as $$
declare
  r public.sync_runs := private.sync_lock_run_core(p_org,p_actor,p_run_id,p_claim_token);
  q numeric;
begin
  select coalesce(sum(
    case when payload->>'status' in ('separating','completed')
      then (payload->>'quantity')::numeric-(payload->>'returned_quantity')::numeric
      else 0
    end
  ),0)
  into q
  from public.sync_staging
  where run_id=r.id;

  if r.row_count<>r.expected_rows or q<>r.expected_quantity then
    raise exception 'Reconciliação de quantidade ou registros não confere.'
      using errcode='22023';
  end if;

  update public.sync_runs
  set status='previewed',net_quantity=q,lease_until=now()+interval '30 minutes'
  where id=r.id
  returning * into r;

  return private.sync_run_payload(r)||jsonb_build_object(
    'sample',
    coalesce(
      (select jsonb_agg(payload)
       from (
         select payload
         from public.sync_staging
         where run_id=r.id
         order by document_id,line_id
         limit 10
       ) t),
      '[]'::jsonb
    )
  );
end
$$;

revoke all on function private.sync_preview_core(uuid,uuid,uuid,uuid)
  from public,anon,authenticated,service_role;

notify pgrst,'reload schema';
commit;
