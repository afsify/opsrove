-- Run as the schema administrator, on the verified OpsRove schema, in one transaction.
do $$
begin
    if current_user <> 'opsrove_schema_admin'
       or not (
            (current_database() = 'postgres' and current_schema() = 'opsrove_app')
            or (current_database() = 'opsrove_verify' and current_schema() ~ '^opsrove_check_[0-9a-f]{16}$')
       )
       or (select max(id) from migrations) is distinct from '005_subscription_rls.sql' then
        raise exception 'Unexpected OpsRove target or latest migration';
    end if;
end $$;

drop policy subscription_tenant_read on subscriptions;
drop policy subscription_tenant_activate on subscriptions;
drop policy subscription_operator_read on subscriptions;
drop policy subscription_operator_toggle on subscriptions;
drop policy entitlement_tenant_read on entitlements;
drop policy entitlement_tenant_activate on entitlements;
alter table subscriptions disable row level security;
alter table entitlements disable row level security;
delete from migrations where id = '005_subscription_rls.sql';
