-- Permite que a RPC protegida de sincronização consolide lotes históricos
-- por até 60 segundos, alinhada ao timeout HTTP do worker.
ALTER FUNCTION public.sync_job_step(text, uuid, text, jsonb)
  SET statement_timeout = '60s';
