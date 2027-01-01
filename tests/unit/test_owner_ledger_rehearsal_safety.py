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
            with (
                patch.object(Path, "lstat", side_effect=FileNotFoundError),
                self.assertRaisesRegex(RuntimeError, "NOT MEASURED"),
            ):
                preflight(Path("/usr/lib/postgresql/16/bin"))

    def test_root_refused(self):
        with patch.dict("os.environ", {}, clear=True), patch("os.geteuid", return_value=0):
            with self.assertRaisesRegex(RuntimeError, "nonroot"):
                preflight(Path("/absent"))

    def test_loader_override_refused(self):
        with patch.dict("os.environ", {"LD_PRELOAD": "/tmp/foreign.so"}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "environment overrides"):
                preflight(Path("/usr/lib/postgresql/16/bin"))

    def test_untrusted_binary_directory_refused(self):
        with patch.dict("os.environ", {}, clear=True), patch("os.geteuid", return_value=1000):
            with self.assertRaisesRegex(RuntimeError, "trusted system directory"):
                preflight(Path("/tmp/postgresql/bin"))

    def test_subprocess_environment_omits_inherited_credentials_and_path(self):
        from scripts.rehearse_owner_ledger_postgres import subprocess_environment

        with patch.dict("os.environ", {"PATH": "/tmp/evil", "TOKEN": "synthetic"}, clear=True):
            self.assertEqual(
                subprocess_environment(Path("/tmp/private-test")),
                {"PATH": "/usr/bin", "LC_ALL": "C", "HOME": "/tmp/private-test", "TMPDIR": "/tmp/private-test"},
            )

    def test_directory_or_binary_writable_or_symlink_refused(self):
        from scripts.rehearse_owner_ledger_postgres import trusted_binary_tree
        from types import SimpleNamespace
        import stat

        for mode, uid in ((stat.S_IFDIR | 0o777, 0), (stat.S_IFDIR | 0o755, 1000), (stat.S_IFLNK | 0o777, 0)):
            with patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=mode, st_uid=uid)):
                with self.assertRaisesRegex(RuntimeError, "Untrusted PostgreSQL"):
                    trusted_binary_tree(Path("/usr/lib/postgresql/16/bin"))

    def test_disposable_setup_revokes_public_temp_and_schema_create(self):
        from unittest.mock import MagicMock
        from scripts.rehearse_owner_ledger_postgres import ADMIN, configure

        connect = MagicMock()
        configure(connect)
        connect.assert_called_once_with(ADMIN)
        statements = [call.args[0] for call in connect.return_value.__enter__.return_value.execute.call_args_list]
        self.assertIn("REVOKE TEMPORARY ON DATABASE postgres FROM PUBLIC", statements)
        self.assertIn("REVOKE CREATE ON SCHEMA public FROM PUBLIC", statements)

    def test_initdb_uses_explicit_utf8_with_c_locale(self):
        init, _ = commands(Path("/usr/lib/postgresql/16/bin"), Path("/tmp/private-test"))
        self.assertIn("--encoding=UTF8", init)

    def test_bootstrap_requires_exact_utf8_server_client_and_login(self):
        from unittest.mock import MagicMock
        from scripts.rehearse_owner_ledger_postgres import ADMIN, verify_bootstrap

        good = {"role": ADMIN, "login": ADMIN, "server_encoding": "UTF8", "client_encoding": "UTF8"}
        db = MagicMock()
        db.execute.return_value.fetchone.return_value = good
        verify_bootstrap(db)
        for change in (
            {"role": ADMIN.encode()},
            {"login": "other"},
            {"server_encoding": "SQL_ASCII"},
            {"client_encoding": "SQL_ASCII"},
        ):
            db.execute.return_value.fetchone.return_value = {**good, **change}
            with self.assertRaisesRegex(RuntimeError, "Disposable PostgreSQL bootstrap mismatch"):
                verify_bootstrap(db)
