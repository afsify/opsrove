-- Runtime grants and existing keys remain in force.
alter table subscriptions enable row level security;
alter table entitlements enable row level security;

create policy subscription_tenant_read on subscriptions for select to opsrove_runtime
using (
    org = nullif(current_setting('opsrove.subscription_tenant', true), '')
    and nullif(current_setting('opsrove.subscription_operator', true), '') is null
);

create policy subscription_tenant_activate on subscriptions for insert to opsrove_runtime
with check (
    org = nullif(current_setting('opsrove.subscription_tenant', true), '')
    and nullif(current_setting('opsrove.subscription_operator', true), '') is null
    and module = 'knowledge' and plan = 'free'
);

create policy entitlement_tenant_read on entitlements for select to opsrove_runtime
using (
    org = nullif(current_setting('opsrove.subscription_tenant', true), '')
    and nullif(current_setting('opsrove.subscription_operator', true), '') is null
);

create policy entitlement_tenant_activate on entitlements for insert to opsrove_runtime
with check (
    org = nullif(current_setting('opsrove.subscription_tenant', true), '')
    and nullif(current_setting('opsrove.subscription_operator', true), '') is null
    and module = 'knowledge'
);

-- Overview gets read access to existing free Knowledge subscriptions only.
-- A mutation needs its own scope and can see only the targeted subscription.
create policy subscription_operator_read on subscriptions for select to opsrove_runtime
using (
    nullif(current_setting('opsrove.subscription_tenant', true), '') is null
    and module = 'knowledge' and plan = 'free'
    and (
        (current_setting('opsrove.subscription_operator', true) = 'overview' and nullif(current_setting('opsrove.subscription_target', true), '') is null)
        or (current_setting('opsrove.subscription_operator', true) = 'target' and org = nullif(current_setting('opsrove.subscription_target', true), ''))
    )
);

create policy subscription_operator_toggle on subscriptions for update to opsrove_runtime
using (
    nullif(current_setting('opsrove.subscription_tenant', true), '') is null
    and module = 'knowledge' and plan = 'free'
    and current_setting('opsrove.subscription_operator', true) = 'target'
    and org = nullif(current_setting('opsrove.subscription_target', true), '')
)
with check (
    nullif(current_setting('opsrove.subscription_tenant', true), '') is null
    and module = 'knowledge' and plan = 'free'
    and current_setting('opsrove.subscription_operator', true) = 'target'
    and org = nullif(current_setting('opsrove.subscription_target', true), '')
);
