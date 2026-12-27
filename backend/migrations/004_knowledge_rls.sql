-- One policy per private content table. Existing grants still govern allowed operations.
-- Text equality rejects unknown settings without attempting casts. Empty settings are denied.
-- The table owner retains maintenance access. The runtime role cannot bypass these policies.

alter table documents enable row level security;
create policy knowledge_tenant on documents for all to opsrove_runtime
    using (org = nullif(current_setting('opsrove.tenant_id', true), ''))
    with check (org = nullif(current_setting('opsrove.tenant_id', true), ''));

alter table passages enable row level security;
create policy knowledge_tenant on passages for all to opsrove_runtime
    using (org = nullif(current_setting('opsrove.tenant_id', true), ''))
    with check (org = nullif(current_setting('opsrove.tenant_id', true), ''));

alter table citations enable row level security;
create policy knowledge_tenant on citations for all to opsrove_runtime
    using (org = nullif(current_setting('opsrove.tenant_id', true), ''))
    with check (org = nullif(current_setting('opsrove.tenant_id', true), ''));

alter table actions enable row level security;
create policy knowledge_tenant on actions for all to opsrove_runtime
    using (org = nullif(current_setting('opsrove.tenant_id', true), ''))
    with check (org = nullif(current_setting('opsrove.tenant_id', true), ''));
