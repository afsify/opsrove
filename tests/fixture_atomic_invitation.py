"""In-memory fixture adapter for the unchanged Stage 68 policy.

The lock and copy-on-write commit model one transaction in one Python process.
This adapter has no database, route, identity or account provisioning authority.
"""

from dataclasses import dataclass
from threading import Lock

from fixture_invitation_policy import Denied, Invitation, Issuer, TargetState, accept_invitation


AREAS = ("module", "docs", "qa", "actions")
Scope = tuple[str, str]


@dataclass(frozen=True)
class BoundInvitation:
    invitation: Invitation
    owner_generation: int
    principal_generation: int


@dataclass(frozen=True)
class OwnerState:
    authority: Issuer
    generation: int


@dataclass(frozen=True)
class PrincipalState:
    active: bool
    generation: int


@dataclass(frozen=True)
class Claim:
    org: str
    principal: str
    generation: int


@dataclass
class FixtureSnapshot:
    invitations: dict[Scope, BoundInvitation]
    owners: dict[Scope, OwnerState]
    principals: dict[Scope, PrincipalState]
    memberships: dict[Scope, str]
    grants: dict[tuple[str, str, str, str], int]

    def copy(self):
        return FixtureSnapshot(
            self.invitations.copy(), self.owners.copy(), self.principals.copy(),
            self.memberships.copy(), self.grants.copy(),
        )


class InjectedWriteFailure(RuntimeError):
    pass


def same_generation(current, bound):
    return type(current) is int and type(bound) is int and current == bound and current > 0


class FixtureInvitationStore:
    def __init__(self, fixture):
        self._lock = Lock()
        self._canonical = fixture.copy()

    def snapshot(self):
        with self._lock:
            return self._canonical.copy()

    def replace_fixture(self, fixture):
        """Simulate an external state change in the synthetic test harness."""
        with self._lock:
            self._canonical = fixture.copy()

    def redeem(self, claim, *, now, fail_after=None):
        def checkpoint(write):
            if fail_after == write:
                raise InjectedWriteFailure("Synthetic write failure")

        scope = (claim.org, claim.principal)
        with self._lock:
            canonical = self._canonical
            bound = canonical.invitations.get(scope)
            principal = canonical.principals.get(scope)
            if bound is None or principal is None:
                raise Denied("Fixture invitation is unavailable")
            invitation = bound.invitation
            owner = canonical.owners.get((claim.org, invitation.issuer))
            if (
                owner is None
                or not same_generation(owner.generation, bound.owner_generation)
                or not same_generation(principal.generation, bound.principal_generation)
            ):
                raise Denied("Fixture authority or principal generation changed")
            target = TargetState(
                org=claim.org, principal=claim.principal, active=principal.active,
                has_membership=scope in canonical.memberships,
            )
            consumed = accept_invitation(
                invitation, owner.authority, target, org=claim.org, principal=claim.principal,
                generation=claim.generation, now=now,
            )
            if any(key[:2] == scope for key in canonical.grants):
                raise Denied("Fixture permission rows already exist")

            staged = canonical.copy()
            staged.memberships[scope] = consumed.role
            checkpoint("membership")
            for area, level in zip(AREAS, consumed.grants.values(), strict=True):
                staged.grants[(*scope, "knowledge", area)] = level
                checkpoint(f"grant:{area}")
            staged.invitations[scope] = BoundInvitation(
                consumed, bound.owner_generation, bound.principal_generation,
            )
            checkpoint("invitation")
            self._canonical = staged
            return consumed
