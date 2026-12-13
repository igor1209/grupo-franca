"""Mensagem recebida no WhatsApp: casa o contato sem varrer a base inteira (E-15)."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import whatsapp
from backend.team import TeamStore


class IncomingTests(unittest.TestCase):
    def test_incoming_matches_without_full_scan(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'sdr.sqlite3'
            store = TeamStore(path)
            uid = store.setup('Long.Test.Password.2030')
            whatsapp.schema(store)
            with store.db:
                for i in range(500):
                    store.db.execute("INSERT INTO leads(name,contact,contact_key,origin,target,phase,created,updated) VALUES (?,?,?,?,?,?,?,?)",
                                     ('C%d' % i, '(81) 9%04d-%04d' % (i, i), '819%04d%04d' % (i, i), 'Outbound', 'B2B', 'opening', 'x', 'x'))
                store.db.execute("INSERT INTO wa_connections(id,name,owner_id,created) VALUES (?,?,?,?)", ('a' * 24, 'Canal', uid, 'x'))
            store.db.close()
            bridge = whatsapp.Bridge(temp, temp, path)
            original, calls = whatsapp.phone, [0]
            def counted(value):
                calls[0] += 1
                return original(value)
            with patch.object(whatsapp, 'phone', counted):
                bridge.event({'connection': 'a' * 24, 'event': 'incoming', 'message_id': 'm1',
                              'timestamp': time.time(), 'phone': '5581900420042'})
            self.assertLessEqual(calls[0], 5)
            store = TeamStore(path)
            try:
                lid = store.db.execute("SELECT id FROM leads WHERE name='C42'").fetchone()[0]
                self.assertEqual(store.db.execute('SELECT lead_id FROM wa_receipts').fetchone()[0], lid)
            finally:
                store.db.close()


if __name__ == '__main__':
    unittest.main()
