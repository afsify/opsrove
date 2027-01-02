-- Synthetic CI fixture, installed inside one transaction by the cluster bootstrapper.
create table {ns}.actors (
    login name primary key, org text not null, principal text not null, unique (org, principal),
    lock_guard boolean not null default false check (not lock_guard)
);
create table {ns}.sealed_proofs (
    digest bytea primary key check (octet_length(digest) = 32),
    actor name not null references {ns}.actors(login), org text not null, target text not null,
    audience text not null, terms jsonb not null, issued_at timestamptz not null,
    expires_at timestamptz not null check (expires_at > issued_at),
    consumed boolean not null default false,
    foreign key (org,target) references {ns}.invitations(org,target)
);
grant select on {ns}.actors to {owner};
grant update (lock_guard) on {ns}.actors to {owner};
grant select on {ns}.sealed_proofs to {owner};
grant insert (digest,actor,org,target,audience,terms,issued_at,expires_at),
    update (consumed) on {ns}.sealed_proofs to {owner};
grant usage on schema {ns} to {broker}, {actor}, {other};

create function {ns}.seal_proof(p_digest bytea, p_org text, p_target text, p_generation bigint)
returns void language plpgsql security definer
set search_path = pg_catalog, pg_temp
as $function$
declare
    invite {ns}.invitations%rowtype;
    recipient {ns}.actors%rowtype;
    at_time timestamptz;
begin
    if session_user::text <> {broker_label} or octet_length(p_digest) is distinct from 32 then
        raise exception 'Fixture proof unavailable' using errcode='42501';
    end if;
    select * into recipient from {ns}.actors where org=p_org and principal=p_target for share;
    if not found then
        raise exception 'Fixture proof unavailable' using errcode='42501';
    end if;
    select * into invite from {ns}.invitations where org=p_org and target=p_target for share;
    if not found then
        raise exception 'Fixture proof unavailable' using errcode='42501';
    end if;
    at_time := clock_timestamp();
    if invite.generation is distinct from p_generation or invite.state <> 'pending'
        or extract(epoch from at_time) < invite.issued_at
        or extract(epoch from at_time) >= invite.expires_at then
        raise exception 'Fixture proof unavailable' using errcode='42501';
    end if;
    insert into {ns}.sealed_proofs(digest,actor,org,target,audience,terms,issued_at,expires_at)
    values (p_digest,recipient.login,p_org,p_target,'fixture-sealed-redemption',to_jsonb(invite),at_time,
            least(at_time + interval '30 seconds', to_timestamp(invite.expires_at)));
end;
$function$;

create function {ns}.redeem_proof(p_proof text, p_org text, p_target text, p_audience text, p_generation bigint)
returns text language plpgsql security definer
set search_path = pg_catalog, pg_temp
as $function$
declare
    proof {ns}.sealed_proofs%rowtype;
    invite {ns}.invitations%rowtype;
    authority {ns}.owners%rowtype;
    subject_record {ns}.principals%rowtype;
    at_time timestamptz;
    epoch numeric;
    cap integer;
begin
    if p_proof is null or p_proof !~ '^[A-Za-z0-9_-]{{43}}$'
        or p_audience is distinct from 'fixture-sealed-redemption' then
        raise exception 'Fixture proof unavailable' using errcode='42501';
    end if;
    select * into proof from {ns}.sealed_proofs
        where digest=sha256(convert_to(p_proof,'UTF8')) for update;
    if not found or proof.consumed or proof.actor <> session_user
        or proof.org is distinct from p_org or proof.target is distinct from p_target
        or proof.audience is distinct from p_audience then
        raise exception 'Fixture proof unavailable' using errcode='42501';
    end if;
    perform 1 from {ns}.actors where login=session_user and org=p_org and principal=p_target for share;
    if not found then
        raise exception 'Fixture proof unavailable' using errcode='42501';
    end if;
    select * into invite from {ns}.invitations where org=p_org and target=p_target for update;
    if not found or invite.generation is distinct from p_generation or to_jsonb(invite) <> proof.terms then
        raise exception 'Fixture proof unavailable' using errcode='42501';
    end if;
    select * into authority from {ns}.owners where org=p_org and principal=invite.issuer for share;
    if not found or authority.generation <= 0 or authority.generation <> invite.owner_generation
        or not authority.active or not authority.live
        or authority.role <> 'owner' or authority.principal = 'fixture-operator'
        or (authority.module,authority.docs,authority.qa,authority.actions) <> (3,3,3,3) then
        raise exception 'Fixture proof unavailable' using errcode='42501';
    end if;
    select * into subject_record from {ns}.principals where org=p_org and principal=p_target for share;
    if not found or not subject_record.active or subject_record.generation <= 0
        or subject_record.generation <> invite.principal_generation
        or exists (select 1 from {ns}.memberships where org=p_org and principal=p_target) then
        raise exception 'Fixture proof unavailable' using errcode='42501';
    end if;
    at_time := clock_timestamp();
    epoch := extract(epoch from at_time);
    cap := case invite.role when 'member' then 2 when 'viewer' then 1 else -1 end;
    -- Deliberate parity with Stage 68: known issuer and target, bounded
    -- lifetime, no prior membership, complete explicit capped grants.
    if at_time < proof.issued_at or at_time >= proof.expires_at
        or invite.state <> 'pending' or invite.generation <= 0
        or invite.issued_at < 0 or invite.expires_at <= invite.issued_at
        or invite.expires_at - invite.issued_at > 86400
        or epoch < invite.issued_at or epoch >= invite.expires_at
        or p_org !~ '^fixture-[a-z0-9][a-z0-9-]{{0,39}}$'
        or p_target !~ '^fixture-[a-z0-9][a-z0-9-]{{0,39}}$'
        or invite.issuer !~ '^fixture-[a-z0-9][a-z0-9-]{{0,39}}$'
        or p_target in (invite.issuer,'fixture-operator')
        or cap < 0 or invite.module not between 0 and cap
        or invite.docs not between 0 and invite.module
        or invite.qa not between 0 and invite.module
        or invite.actions not between 0 and invite.module then
        raise exception 'Fixture proof unavailable' using errcode='42501';
    end if;
    insert into {ns}.memberships(org,principal,role) values (p_org,p_target,invite.role);
    insert into {ns}.permissions(org,principal,area,level) values
        (p_org,p_target,'module',invite.module), (p_org,p_target,'docs',invite.docs),
        (p_org,p_target,'qa',invite.qa), (p_org,p_target,'actions',invite.actions);
    update {ns}.invitations set state='consumed' where org=p_org and target=p_target;
    update {ns}.sealed_proofs set consumed=true where digest=proof.digest;
    return 'consumed';
end;
$function$;

alter function {ns}.seal_proof(bytea,text,text,bigint) owner to {owner};
alter function {ns}.redeem_proof(text,text,text,text,bigint) owner to {owner};
revoke all on function {ns}.seal_proof(bytea,text,text,bigint) from public;
revoke all on function {ns}.redeem_proof(text,text,text,text,bigint) from public;
grant execute on function {ns}.seal_proof(bytea,text,text,bigint) to {broker};
grant execute on function {ns}.redeem_proof(text,text,text,text,bigint) to {actor}, {other};
