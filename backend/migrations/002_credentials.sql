-- Legacy bearer sessions cannot be upgraded into verified logins.
delete from sessions;
alter table sessions rename column token to token_hash;
alter table sessions alter column person set not null,
 add column created timestamptz not null default clock_timestamp(),
 add column revoked timestamptz,
 add constraint digest_format check(token_hash ~ '^[a-f0-9]{64}$');
create index sessions_person on sessions(person) where revoked is null;
create table credentials(
 person text primary key references users,
 salt bytea not null unique check(octet_length(salt)=16),
 verifier bytea not null check(octet_length(verifier)=32)
);
create table login_window(
 singleton boolean primary key check(singleton),
 started timestamptz not null default clock_timestamp(),
 failures integer not null default 0
);
insert into login_window(singleton) values(true);
create function revoke_disabled() returns trigger language plpgsql as $$
begin
 update sessions set revoked=clock_timestamp() where person=new.id and revoked is null;
 return new;
end $$;
create trigger revoke_disabled after update of active on users
 for each row when (new.active is not true) execute function revoke_disabled();
