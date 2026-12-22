begin;

-- Evita reavaliar auth.uid() para cada linha durante a leitura fiscal.
-- A regra de organização e permissões permanece idêntica.
alter policy fiscal_request_scope
on public.fiscal_requests
using (
  organization_id = private.current_organization()
  and private.has_permission('fiscal.view'::text)
  and (
    requester_id = (select auth.uid())
    or private.has_permission('fiscal.audit'::text)
  )
);

commit;
