-- As wrappers public.inactive_products_list/set são SECURITY INVOKER (language sql),
-- portanto o papel authenticated precisa de EXECUTE nas funções private.* correspondentes
-- (que validam permissão internamente via private.require_permission).
grant execute on function private.inactive_products_list() to authenticated;
grant execute on function private.inactive_products_set(jsonb) to authenticated;

notify pgrst, 'reload schema';
