"""Exercise the fixture transaction mechanics, using Stage 68 for decisions."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier

from fixture_atomic_invitation import (
    BoundInvitation, Claim, FixtureInvitationStore, FixtureSnapshot, InjectedWriteFailure,
    OwnerState, PrincipalState,
)
from fixture_invitation_policy import Denied, Grants, Issuer, TargetState, issue_invitation


ORG, PRINCIPAL = "fixture-cedar", "fixture-reviewer"
SCOPE = (ORG, PRINCIPAL)
CLAIM = Claim(ORG, PRINCIPAL, 1)
OWNER = Issuer(
    org=ORG, principal="fixture-owner", role="owner", active=True, live=True,
    grants=Grants(module=3, docs=3, qa=3, actions=3),
)
OWNER_SCOPE = (ORG, OWNER.principal)
GRANTS = Grants(module=2, docs=1, qa=0, actions=2)


def fixture_store():
    invitation = issue_invitation(
        OWNER, TargetState(org=ORG, principal=PRINCIPAL, active=True, has_membership=False),
        role="member", grants=GRANTS, now=100, expires_at=200, current=None,
    )
    return FixtureInvitationStore(FixtureSnapshot(
        invitations={SCOPE: BoundInvitation(invitation, 3, 5)},
        owners={OWNER_SCOPE: OwnerState(OWNER, 3)},
        principals={SCOPE: PrincipalState(True, 5)},
        memberships={("fixture-delta", PRINCIPAL): "viewer"},
        grants={("fixture-delta", PRINCIPAL, "knowledge", "docs"): 1},
    ))


class FixtureAtomicInvitation(unittest.TestCase):
    def assert_denied_unchanged(self, store, claim=CLAIM, now=150):
        before = store.snapshot()
        with self.assertRaises(Denied):
            store.redeem(claim, now=now)
        self.assertEqual(store.snapshot(), before)

    def test_commit_preserves_invitation_terms_and_all_explicit_grants(self):
        store = fixture_store()
        before = store.snapshot()
        consumed = store.redeem(CLAIM, now=150)
        after = store.snapshot()
        self.assertEqual(consumed, replace(before.invitations[SCOPE].invitation, state="consumed"))
        self.assertEqual(after.invitations[SCOPE], replace(before.invitations[SCOPE], invitation=consumed))
        self.assertEqual(after.memberships, before.memberships | {SCOPE: "member"})
        self.assertEqual(after.grants, before.grants | {
            (*SCOPE, "knowledge", "module"): 2, (*SCOPE, "knowledge", "docs"): 1,
            (*SCOPE, "knowledge", "qa"): 0, (*SCOPE, "knowledge", "actions"): 2,
        })

    def test_two_contenders_share_one_commit_and_one_denial(self):
        store = fixture_store()
        gate = Barrier(2, timeout=5)

        def contender():
            gate.wait()
            try:
                return store.redeem(CLAIM, now=150).state
            except Denied:
                return "denied"

        with ThreadPoolExecutor(max_workers=2) as pool:
            attempts = [pool.submit(contender) for _ in range(2)]
            self.assertCountEqual([future.result(timeout=10) for future in attempts], ["consumed", "denied"])
        self.assertEqual(store.snapshot().memberships[SCOPE], "member")
        self.assertEqual(sum(key[:2] == SCOPE for key in store.snapshot().grants), 4)
        self.assert_denied_unchanged(store)

    def test_failure_after_each_staged_write_publishes_nothing(self):
        for failure in ("membership", "grant:module", "grant:docs", "grant:qa", "grant:actions", "invitation"):
            with self.subTest(failure=failure):
                store = fixture_store()
                before = store.snapshot()
                with self.assertRaises(InjectedWriteFailure):
                    store.redeem(CLAIM, now=150, fail_after=failure)
                self.assertEqual(store.snapshot(), before)
                self.assertEqual(store.redeem(CLAIM, now=150).state, "consumed")

    def test_new_membership_or_orphan_grants_block_without_overwriting(self):
        for existing_membership in (True, False):
            store = fixture_store()
            current = store.snapshot()
            if existing_membership:
                current.memberships[SCOPE] = "viewer"
            else:
                current.grants[(*SCOPE, "knowledge", "docs")] = 0
            store.replace_fixture(current)
            self.assert_denied_unchanged(store)

    def test_replacement_revocation_expiry_and_foreign_scope_are_denied(self):
        for change in (dict(generation=2), dict(state="revoked")):
            store = fixture_store()
            current = store.snapshot()
            bound = current.invitations[SCOPE]
            current.invitations[SCOPE] = replace(bound, invitation=replace(bound.invitation, **change))
            store.replace_fixture(current)
            self.assert_denied_unchanged(store)
        store = fixture_store()
        self.assert_denied_unchanged(store, now=200)
        self.assert_denied_unchanged(store, replace(CLAIM, org="fixture-delta"))

    def test_owner_and_principal_are_reread_from_canonical_state(self):
        for owner in (OwnerState(replace(OWNER, live=False), 3), OwnerState(OWNER, 4)):
            store = fixture_store()
            current = store.snapshot()
            current.owners[OWNER_SCOPE] = owner
            store.replace_fixture(current)
            self.assert_denied_unchanged(store)
        for principal in (PrincipalState(False, 5), PrincipalState(True, 6)):
            store = fixture_store()
            current = store.snapshot()
            current.principals[SCOPE] = principal
            store.replace_fixture(current)
            self.assert_denied_unchanged(store)
