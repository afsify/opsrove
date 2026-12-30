"""Fictional inputs and a credential storage double for GitHub Actions."""

import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from backend.app import reviewer_provisioner as preview


def derive(password, salt):
    return hashlib.sha256(salt + password.encode()).digest()


class CredentialStore:
    def __init__(self, existing=None):
        self.rows = dict(existing or {})
        self.inserts = []

    def execute(self, statement, params=()):
        if statement == "select exists (select 1 from credentials where person not in (%s, %s)) as found":
            self.selected = {"found": bool(set(self.rows) - set(params))}
            return self
        if statement == "select salt, verifier from credentials where person = %s for update":
            person, = params
            self.selected = self.rows.get(person)
            return self
        if statement == "insert into credentials (person, salt, verifier) values (%s, %s, %s)":
            person, salt, verifier = params
            if person in self.rows:
                raise AssertionError("Unexpected overwrite")
            self.inserts.append(person)
            self.rows[person] = {"salt": salt, "verifier": verifier}
            return self
        raise AssertionError("Unexpected credential operation")

    def fetchone(self):
        return self.selected


class PreviewProvisionerTests(unittest.TestCase):
    def test_configuration_refuses_before_migrations_or_connect(self):
        with TemporaryDirectory() as scratch:
            ca = Path(scratch, "fixture-ca.pem")
            ca.touch()
            options = dict(ENABLE="fictional-only", DB_NAME=preview.DATABASE, DB_USER=preview.ADMIN,
                           DB_HOST="db.opsrove.test", DB_PORT="45489", DB_TLS="verify-full",
                           DB_CA=str(ca), DB_PASSWORD="A" * 43,
                           MIRA_PASSWORD="B" * 43, NILA_PASSWORD="C" * 43)
            env = {"OPS_PREVIEW_PROVISION_" + name: value for name, value in options.items()}
            self.assertEqual(preview.validate_options(env)[:3], ("db.opsrove.test", 45489, ca))
            cases = (("ENABLE", ""), ("DB_NAME", "postgres"), ("DB_USER", "opsrove_runtime"),
                     ("DB_HOST", "127.0.0.1"), ("DB_PORT", "65536"), ("DB_TLS", "require"),
                     ("DB_CA", "relative.pem"), ("DB_PASSWORD", ""), ("NILA_PASSWORD", "B" * 43))
            with patch.object(preview, "migration_sources") as source:
                for setting, invalid in cases:
                    with self.subTest(setting=setting), self.assertRaises(preview.Refused):
                        preview.run(env | {"OPS_PREVIEW_PROVISION_" + setting: invalid})
                with self.assertRaises(preview.Refused):
                    preview.run(env | {"PGHOSTADDR": "127.0.0.1"})
                source.assert_not_called()

    def test_attestation_failure_precedes_any_other_boundary(self):
        connection = Mock()
        with patch.object(preview, "check_database", side_effect=preview.Refused("identity")):
            with self.assertRaises(preview.Refused):
                preview.provision(connection, [], ("first", "second"), derive)
        connection.execute.assert_called_once_with("set transaction isolation level serializable")

    def test_first_seeds_only_two_and_repeat_preserves_verifiers(self):
        connection = CredentialStore()
        salts = iter((b"a" * 16, b"b" * 16))
        self.assertEqual(preview.seed_credentials(connection, ("first", "second"), derive,
                                                  lambda _: next(salts)), 2)
        snapshot = dict(connection.rows)
        self.assertEqual(preview.seed_credentials(connection, ("first", "second"), derive,
                                                  lambda _: self.fail("Repeat allocated a salt")), 0)
        self.assertEqual(connection.inserts, ["Mira", "Nila"])
        self.assertEqual(connection.rows, snapshot)

    def test_mismatch_blocks_even_an_earlier_missing_account(self):
        salt = b"x" * 16
        original = {"Nila": {"salt": salt, "verifier": derive("existing", salt)}}
        connection = CredentialStore(original)
        with self.assertRaises(preview.Refused):
            preview.seed_credentials(connection, ("first", "changed"), derive)
        self.assertEqual(connection.rows, original)
        self.assertEqual(connection.inserts, [])

    def test_unexpected_credential_owner_blocks_all_inserts(self):
        connection = CredentialStore({"Sam": {}})
        with self.assertRaises(preview.Refused):
            preview.seed_credentials(connection, ("first", "second"), derive)
        self.assertEqual(connection.inserts, [])


if __name__ == "__main__":
    unittest.main()
