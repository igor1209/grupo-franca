import os
import secrets
import sqlite3 as plain
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import database
from backend.core import Store


class EncryptedDatabase(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.keyfile = self.dir / 'db.key'
        self.keyfile.write_text(secrets.token_hex(32))
        self.env = mock.patch.dict(os.environ, {'GF_DB_KEY_FILE': str(self.keyfile)})
        self.env.start()
        self.addCleanup(self.env.stop)

    def test_store_file_is_ciphertext_and_reopens_with_key(self):
        path = self.dir / 'sdr.sqlite3'
        store = Store(path)
        store.create('Ana', 'Empresa', '11999990000')
        store.db.commit()
        store.db.close()
        raw = path.read_bytes()
        self.assertNotIn(b'SQLite format 3', raw[:16])
        self.assertNotIn(b'11999990000', raw)
        with self.assertRaises(plain.DatabaseError):
            plain.connect(path).execute('SELECT count(*) FROM leads').fetchone()
        self.assertEqual(Store(path).leads()[0]['contact'], '11999990000')

    def test_wrong_key_is_refused(self):
        path = self.dir / 'sdr.sqlite3'
        Store(path).db.close()
        self.keyfile.write_text(secrets.token_hex(32))
        with self.assertRaises(database.sqlite3.DatabaseError):
            Store(path)

    def test_malformed_key_is_refused(self):
        self.keyfile.write_text('curta')
        with self.assertRaises(RuntimeError):
            database.connect(':memory:')


class Migration(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.keyfile = self.dir / 'private' / 'db.key'
        self.env = mock.patch.dict(os.environ, {'GF_DB_KEY_FILE': str(self.keyfile)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.path = self.dir / 'sdr.sqlite3'
        store = Store(self.path)
        store.create('Ana', 'Empresa', '11999990000')
        store.db.execute('PRAGMA user_version=2')
        store.db.commit()
        store.db.close()

    def test_encrypt_file_keeps_data_and_moves_plain_copy_aside(self):
        original = database.encrypt_file(self.path)
        self.assertEqual(original.parent, self.dir / 'backups')
        self.assertIn(b'11999990000', original.read_bytes())
        self.assertNotIn(b'11999990000', self.path.read_bytes())
        self.assertEqual(self.keyfile.stat().st_mode & 0o777, 0o600)
        db = database.connect(self.path)
        self.assertEqual(db.execute('SELECT contact FROM leads').fetchone()[0], '11999990000')
        self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 2)

    def test_encrypt_refuses_when_key_already_exists(self):
        self.keyfile.parent.mkdir()
        self.keyfile.write_text(secrets.token_hex(32))
        with self.assertRaises(RuntimeError):
            database.encrypt_file(self.path)

    def test_export_plain_reads_encrypted_database(self):
        database.encrypt_file(self.path)
        copy = self.dir / 'copia.sqlite3'
        database.export_plain(self.path, copy)
        with plain.connect(copy) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('SELECT contact FROM leads').fetchone()[0], '11999990000')
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 2)


class OpeningDoesNotWrite(unittest.TestCase):
    def test_opening_store_does_not_write(self):
        from backend.team import TeamStore
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'sdr.sqlite3'
            store = TeamStore(path)
            uid = store.setup('Long.Test.Password.2030')
            store.create('Ana', 'Empresa', '11999990000')
            store.db.close()
            TeamStore(path).db.close()  # primeira abertura com gerente completa a carteira
            watcher = plain.connect(path)
            try:
                before = watcher.execute('PRAGMA data_version').fetchone()[0]
                for _ in range(3):
                    TeamStore(path).db.close()
                self.assertEqual(watcher.execute('PRAGMA data_version').fetchone()[0], before)
                # Contato novo sem carteira ainda é completado na abertura.
                store = TeamStore(path)
                with store.db:
                    store.db.execute("INSERT INTO leads(name,origin,target,phase,created,updated) VALUES ('Bia','Outbound','B2B','opening','x','x')")
                store.db.close()
                store = TeamStore(path)
                self.assertEqual(store.db.execute('SELECT count(*) FROM team_assignments WHERE user_id=?', (uid,)).fetchone()[0], 2)
                store.db.close()
            finally:
                watcher.close()


if __name__ == '__main__':
    unittest.main()
