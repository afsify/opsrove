-- Grants are reviewed per migration. Objects created later receive no runtime access by default.
revoke all on function revoke_disabled() from public;
grant select on users, orgs, staff, modules, plans, subscriptions, entitlements,
    permissions, documents, passages, citations, actions, usage, audit,
    login_window, sessions to opsrove_runtime;
grant select (person, salt, verifier) on credentials to opsrove_runtime;
grant update (active) on users, orgs, modules, subscriptions to opsrove_runtime;
grant update (role, active) on staff to opsrove_runtime;
grant update (level) on permissions to opsrove_runtime;
grant update (started, failures) on login_window to opsrove_runtime;
grant insert (token_hash, person, expires), update (revoked) on sessions to opsrove_runtime;
grant insert (org, module, plan) on subscriptions to opsrove_runtime;
grant insert (org, module) on entitlements to opsrove_runtime;
grant insert (org, name, body), delete on documents to opsrove_runtime;
grant insert (org, doc, section, first_line, last_line, quote) on passages to opsrove_runtime;
grant insert (org, passage), update (passage) on citations to opsrove_runtime;
grant insert (org, title, description, status, assignee, citation),
    update (title, description, status, assignee, citation), delete on actions to opsrove_runtime;
grant insert (org, operation), update (total) on usage to opsrove_runtime;
grant insert (actor, org, operation) on audit to opsrove_runtime;
grant usage on sequence actions_id_seq, citations_id_seq, documents_id_seq, passages_id_seq
    to opsrove_runtime;
