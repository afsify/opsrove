"""Pure synthetic membership decisions. No identity proof or durable state.

Callers supply trusted current snapshots. A future adapter must compare and
consume the canonical generation in the same transaction as membership creation.
"""

import re
from dataclasses import dataclass, replace


MEMBERSHIP_CAPS = {"member": 2, "viewer": 1}
MAX_LIFETIME_SECONDS = 86_400
FIXTURE_LABEL = re.compile(r"fixture-[a-z0-9][a-z0-9-]{0,39}")


class Denied(ValueError):
    pass


@dataclass(frozen=True, kw_only=True)
class Grants:
    module: int
    docs: int
    qa: int
    actions: int

    def values(self):
        return self.module, self.docs, self.qa, self.actions


@dataclass(frozen=True, kw_only=True)
class Issuer:
    org: str
    principal: str
    role: str
    active: bool
    live: bool
    grants: Grants


@dataclass(frozen=True, kw_only=True)
class TargetState:
    org: str
    principal: str
    active: bool
    has_membership: bool  # Includes inactive or incomplete membership.


@dataclass(frozen=True, kw_only=True)
class Invitation:
    org: str
    issuer: str
    target: str
    role: str
    grants: Grants
    generation: int
    issued_at: int
    expires_at: int
    state: str = "pending"


def require(condition, message):
    if not condition:
        raise Denied(message)


def fixture_label(value):
    return isinstance(value, str) and FIXTURE_LABEL.fullmatch(value) is not None


def authorize(issuer, org):
    require(fixture_label(org) and issuer.org == org and fixture_label(issuer.principal)
            and issuer.principal != "fixture-operator"
            and issuer.role == "owner" and issuer.active is True and issuer.live is True
            and type(issuer.grants) is Grants
            and all(type(level) is int and level == 3 for level in issuer.grants.values()),
            "Current fixture owner authority required")


def verify_target(target, org, principal):
    require(target.org == org and target.principal == principal and fixture_label(principal)
            and principal != "fixture-operator" and target.active is True
            and target.has_membership is False, "Target is unavailable for admission")


def verify_grants(role, grants):
    require(isinstance(role, str) and role in MEMBERSHIP_CAPS and type(grants) is Grants,
            "Explicit member or viewer grants required")
    require(all(type(level) is int and 0 <= level <= MEMBERSHIP_CAPS[role] for level in grants.values())
            and max(grants.docs, grants.qa, grants.actions) <= grants.module, "Grants exceed the allowed scope")


def verify_record(invite):
    require(fixture_label(invite.org) and fixture_label(invite.target) and fixture_label(invite.issuer)
            and invite.target not in (invite.issuer, "fixture-operator")
            and type(invite.generation) is int and invite.generation > 0
            and type(invite.issued_at) is int and type(invite.expires_at) is int
            and 0 <= invite.issued_at < invite.expires_at <= invite.issued_at + MAX_LIFETIME_SECONDS
            and invite.state in ("pending", "revoked", "consumed"), "Invalid fixture invitation record")
    verify_grants(invite.role, invite.grants)


def issue_invitation(issuer, target, *, role, grants, now, expires_at, current):
    """Issue for a known active fixture principal with no membership in this org."""
    authorize(issuer, target.org)
    verify_target(target, target.org, target.principal)
    verify_grants(role, grants)
    require(target.principal != issuer.principal and type(now) is int and type(expires_at) is int
            and 0 <= now < expires_at <= now + MAX_LIFETIME_SECONDS, "Invalid target or lifetime")
    generation = 1
    if current is not None:
        verify_record(current)
        require((current.org, current.target) == (target.org, target.principal)
                and now >= current.issued_at
                and (current.state == "revoked" or
                     (current.state == "pending" and now >= current.expires_at)),
                "Duplicate fixture invitation")
        generation = current.generation + 1
    return Invitation(
        org=target.org, issuer=issuer.principal, target=target.principal,
        role=role, grants=grants, generation=generation, issued_at=now, expires_at=expires_at,
    )


def pending_invitation(current, issuer, generation):
    verify_record(current)
    authorize(issuer, current.org)
    require(current.issuer == issuer.principal and type(generation) is int
            and current.generation == generation and current.state == "pending",
            "Invitation generation is unavailable")


def revoke_invitation(current, issuer, *, generation):
    pending_invitation(current, issuer, generation)
    return replace(current, state="revoked")


def accept_invitation(current, issuer, target, *, principal, org, generation, now):
    """Return the consumed record with the original, immutable membership terms."""
    pending_invitation(current, issuer, generation)
    require(org == current.org and principal == current.target, "Invitation target does not match")
    verify_target(target, current.org, current.target)
    require(type(now) is int and current.issued_at <= now < current.expires_at, "Invitation expired or not yet valid")
    return replace(current, state="consumed")
