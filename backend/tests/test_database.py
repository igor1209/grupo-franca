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


if __name__ == '__main__':
    unittest.main()
