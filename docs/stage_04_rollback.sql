-- Execute as the schema owner with the application schema explicitly selected.
-- This script is intentionally outside the forward migration directory.
do $$
begin
    if current_user <> 'opsrove_schema_admin'
       or not (
            (current_database() = 'postgres' and current_schema() = 'opsrove_app')
            or (current_database() = 'opsrove_verify' and current_schema() ~ '^opsrove_check_[0-9a-f]{16}$')
       )
       or (select max(id) from migrations) is distinct from '004_knowledge_rls.sql' then
        raise exception 'Unexpected OpsRove target or latest migration';
    end if;
end $$;

drop policy knowledge_tenant on documents;
alter table documents disable row level security;
drop policy knowledge_tenant on passages;
alter table passages disable row level security;
drop policy knowledge_tenant on citations;
alter table citations disable row level security;
drop policy knowledge_tenant on actions;
alter table actions disable row level security;
delete from migrations where id = '004_knowledge_rls.sql';
