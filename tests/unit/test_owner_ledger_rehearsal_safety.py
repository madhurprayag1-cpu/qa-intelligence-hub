"""Local safety controls only; these are not native PostgreSQL evidence."""

from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from scripts.rehearse_owner_ledger_postgres import commands, preflight


class RehearsalSafetyTests(TestCase):
    def test_server_uses_private_socket_and_no_tcp(self):
        init, launch = commands(Path("/usr/lib/postgresql/16/bin"), Path("/tmp/private-test"))
        self.assertIn("--auth-host=reject", init)
        self.assertEqual(launch[launch.index("-h") + 1], "")
        self.assertEqual(launch[launch.index("-k") + 1], "/tmp/private-test")
        self.assertIn("unix_socket_permissions=0700", launch)

    def test_pg_environment_override_refused_before_connection(self):
        with patch.dict("os.environ", {"PGHOST": "external.invalid"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "environment overrides"):
                preflight(Path("/absent"))

    def test_missing_binaries_never_reports_pass(self):
        with patch.dict("os.environ", {}, clear=True), patch("os.geteuid", return_value=1000):
            with self.assertRaisesRegex(RuntimeError, "NOT MEASURED"):
                preflight(Path("/nonexistent/qa-test-postgres-bin"))

    def test_root_refused(self):
        with patch.dict("os.environ", {}, clear=True), patch("os.geteuid", return_value=0):
            with self.assertRaisesRegex(RuntimeError, "nonroot"):
                preflight(Path("/absent"))
