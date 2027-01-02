"""Synthetic policy cases. These grant no app permissions."""

import unittest
from dataclasses import FrozenInstanceError, replace

from fixture_invitation_policy import (
    Denied, Grants, Issuer, TargetState, accept_invitation, issue_invitation, revoke_invitation,
)


OWNER = Issuer(
    org="fixture-cedar", principal="fixture-owner", role="owner", active=True, live=True,
    grants=Grants(module=3, docs=3, qa=3, actions=3),
)
TARGET = TargetState(org=OWNER.org, principal="fixture-reviewer", active=True, has_membership=False)
VIEW = Grants(module=1, docs=1, qa=0, actions=0)


def issue(*, issuer=OWNER, target=TARGET, current=None, grants=VIEW, role="viewer", now=100, expires_at=200):
    return issue_invitation(issuer, target, current=current, role=role,
                            grants=grants, now=now, expires_at=expires_at)


def accept(current, *, issuer=OWNER, target=TARGET, principal=TARGET.principal,
           org=TARGET.org, generation=None, now=150):
    return accept_invitation(current, issuer, target, principal=principal, org=org,
                             generation=current.generation if generation is None else generation, now=now)


class FixtureInvitationPolicy(unittest.TestCase):
    def test_consumption_preserves_immutable_org_and_membership_terms(self):
        invited = issue()
        consumed = accept(invited)
        self.assertEqual(consumed, replace(invited, state="consumed"))
        self.assertEqual(consumed.grants, VIEW)
        self.assertEqual(invited.state, "pending")
        with self.assertRaises(FrozenInstanceError):
            invited.target = "fixture-other"
        with self.assertRaises(FrozenInstanceError):
            consumed.grants.actions = 3

    def test_current_owner_authority_is_checked_at_issue_and_accept(self):
        invited = issue()
        for change in (
            dict(role="admin"), dict(active=False), dict(live=False), dict(org="fixture-delta"),
            dict(grants=Grants(module=3, docs=3, qa=3, actions=2)), dict(principal="fixture-operator"),
        ):
            issuer = replace(OWNER, **change)
            with self.subTest(change=change):
                with self.assertRaises(Denied):
                    issue(issuer=issuer)
                with self.assertRaises(Denied):
                    accept(invited, issuer=issuer)
        with self.assertRaises(Denied):
            accept(invited, issuer=replace(OWNER, principal="fixture-replacement-owner"))

    def test_cross_org_principal_and_existing_membership_are_denied(self):
        invited = issue()
        for claim in (
            dict(org="fixture-delta"), dict(principal="fixture-other"),
            dict(target=replace(TARGET, has_membership=True)),
            dict(target=replace(TARGET, active=False)), dict(target=replace(TARGET, org="fixture-delta")),
        ):
            with self.subTest(claim=claim), self.assertRaises(Denied):
                accept(invited, **claim)
        for target in (replace(TARGET, has_membership=True), replace(TARGET, active=False),
                       replace(TARGET, principal=OWNER.principal), replace(TARGET, principal="fixture-operator")):
            with self.assertRaises(Denied):
                issue(target=target)

    def test_permission_matrix_is_complete_explicit_and_bounded(self):
        with self.assertRaises(TypeError):
            Grants(module=1, docs=1, qa=0)
        for role, grants in (
            ("owner", VIEW), ("admin", VIEW), ("viewer", replace(VIEW, docs=2)),
            ("member", replace(VIEW, module=0)), ("viewer", replace(VIEW, qa=True)),
            ("member", replace(VIEW, actions=-1)), ("viewer", {"module": 1}),
        ):
            with self.subTest(role=role, grants=grants), self.assertRaises(Denied):
                issue(role=role, grants=grants)
        member = Grants(module=2, docs=1, qa=2, actions=0)
        self.assertEqual(accept(issue(role="member", grants=member)).grants, member)

    def test_lifetime_checks_include_exact_expiry_boundary(self):
        invited = issue()
        self.assertEqual(accept(invited, now=100).state, "consumed")
        for time in (99, 200, 201, True):
            with self.assertRaises(Denied):
                accept(invited, now=time)
        for expiry in (100, 86_501):
            with self.assertRaises(Denied):
                issue(expires_at=expiry)

    def test_pending_duplicates_and_consumed_replay_are_denied(self):
        invited = issue()
        with self.assertRaises(Denied):
            issue(current=invited)
        consumed = accept(invited)
        with self.assertRaises(Denied):
            accept(consumed)
        with self.assertRaises(Denied):
            issue(current=consumed, now=250, expires_at=300)

    def test_revocation_and_expiry_supersede_the_old_generation(self):
        invited = issue()
        with self.assertRaises(Denied):
            revoke_invitation(invited, OWNER, generation=2)
        revoked = revoke_invitation(invited, OWNER, generation=1)
        with self.assertRaises(Denied):
            accept(revoked)
        for current in (revoked, invited):
            reissued = issue(current=current, now=200, expires_at=300)
            self.assertEqual(reissued.generation, 2)
            with self.assertRaises(Denied):
                accept(reissued, generation=1, now=250)
            self.assertEqual(accept(reissued, now=250).state, "consumed")
