import sqlite3
import tempfile
import unittest
from unittest import mock

from vskr.access import accounts


class TestAccountsSchemaOnce(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        patcher = mock.patch.dict("os.environ", {"VSKR__PATHS__DATA_DIR": self.temp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp.cleanup)
        self.statements = []
        real_connect = sqlite3.connect

        def traced_connect(*args, **kwargs):
            connection = real_connect(*args, **kwargs)
            connection.set_trace_callback(self.statements.append)
            return connection

        patcher = mock.patch.object(accounts.sqlite3, "connect", traced_connect)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _ddl_count(self):
        return sum(1 for text in self.statements if "CREATE TABLE IF NOT EXISTS users" in text)

    def test_schema_block_runs_once_per_database_file(self):
        for _ in range(3):
            with accounts._connect():
                pass
        self.assertEqual(self._ddl_count(), 1)
        with accounts._connect() as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], accounts.SCHEMA_VERSION)
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def test_schema_block_runs_again_when_database_file_is_recreated(self):
        with accounts._connect():
            pass
        (accounts._database_path()).unlink()
        for suffix in ("-wal", "-shm"):
            accounts._database_path().with_name("accounts.sqlite3" + suffix).unlink(missing_ok=True)
        with accounts._connect() as db:
            self.assertIsNotNone(db.execute(
                "SELECT name FROM sqlite_master WHERE name = 'user_sessions'").fetchone())
        self.assertEqual(self._ddl_count(), 2)

    def test_schema_block_runs_again_for_a_different_data_dir(self):
        with accounts._connect():
            pass
        with tempfile.TemporaryDirectory() as other, \
                mock.patch.dict("os.environ", {"VSKR__PATHS__DATA_DIR": other}):
            with accounts._connect():
                pass
        self.assertEqual(self._ddl_count(), 2)

    def test_legacy_conversation_scope_is_repaired_once_on_old_database(self):
        path = accounts._database_path()
        with accounts._connect() as db:
            db.execute("INSERT INTO users(user_id, username, password_hash, created_at) VALUES ('u','u','h',1)")
            db.execute("""INSERT INTO conversations(conversation_id, user_id, title, created_at, updated_at,
                          source_id, source_type, scope_type) VALUES ('c','u','t',1,1,'v1','video','library')""")
            db.execute("PRAGMA user_version = 0")
        with accounts._connect() as db:
            self.assertEqual(db.execute("SELECT scope_type FROM conversations").fetchone()[0], "source")
        self.assertTrue(path.exists())


class TestSessionLastSeenThrottle(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        patcher = mock.patch.dict("os.environ", {"VSKR__PATHS__DATA_DIR": self.temp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.temp.cleanup)

    def _last_seen(self):
        with accounts._connect() as db:
            return db.execute("SELECT last_seen FROM user_sessions").fetchone()[0]

    def test_last_seen_is_written_at_most_once_a_minute(self):
        accounts.register("hoc.vien", "mat-khau-dai-du")
        token, _user = accounts.create_session("hoc.vien", "mat-khau-dai-du")
        start = self._last_seen()
        with mock.patch.object(accounts.time, "time", return_value=start + 30):
            self.assertIsNotNone(accounts.get_session(token))
        self.assertEqual(self._last_seen(), start)
        later = start + accounts.LAST_SEEN_WRITE_INTERVAL + 1
        with mock.patch.object(accounts.time, "time", return_value=later):
            self.assertIsNotNone(accounts.get_session(token))
        self.assertEqual(self._last_seen(), later)

    def test_idle_expiry_is_unchanged(self):
        accounts.register("hoc.vien", "mat-khau-dai-du")
        token, _user = accounts.create_session("hoc.vien", "mat-khau-dai-du")
        start = self._last_seen()
        with mock.patch.object(accounts.time, "time", return_value=start + accounts.SESSION_IDLE_TTL):
            self.assertIsNone(accounts.get_session(token))


if __name__ == "__main__":
    unittest.main()
