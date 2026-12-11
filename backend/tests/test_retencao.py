"""Retenção (LGPD): apaga só contatos parados há mais que o prazo, e só quando pedido."""
from pathlib import Path
import tempfile
import unittest

from backend.team import TeamStore


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = TeamStore(Path(self.temp.name) / 'sdr.sqlite3')
        self.store.setup('Long.Test.Password.2030')
        self.old = self.store.create('Antigo', 'A', 'antigo@example.test')
        self.recent_msg = self.store.create('Falou ontem', 'B', 'b@example.test')
        self.new = self.store.create('Novo', 'C', 'c@example.test')
        with self.store.db as db:
            for lid in (self.old, self.recent_msg):
                db.execute("UPDATE leads SET created='2023-01-01T09:00:00', updated='2023-01-01T09:00:00' WHERE id=?", (lid,))
                db.execute("UPDATE messages SET created='2023-01-01T09:00:00' WHERE lead_id=?", (lid,))
        self.store.message(self.recent_msg, 'user', 'oi de novo')

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def test_lists_only_stale_contacts_and_deletes_only_when_asked(self):
        self.assertEqual(self.store.stale_leads(24), [self.old])
        self.assertEqual(self.store.purge_stale(24, apply=False), [self.old])
        self.assertIsNotNone(self.store.lead(self.old))
        self.assertEqual(self.store.purge_stale(24, apply=True), [self.old])
        self.assertIsNone(self.store.lead(self.old))
        self.assertIsNotNone(self.store.lead(self.recent_msg))
        audit = self.store.db.execute("SELECT detail FROM team_audit WHERE action='gf_lead_delete'").fetchone()[0]
        self.assertIn('retencao', audit)

    def test_won_clients_and_recent_events_calls_or_whatsapp_are_kept(self):
        from backend import whatsapp
        whatsapp.schema(self.store)
        ids = {}
        for name in ('ganho', 'evento', 'ligacao', 'whatsapp'):
            ids[name] = self.store.create(name, name, name + '@example.test')
        recent = '2030-01-01T09:00:00'
        with self.store.db as db:
            for lid in ids.values():
                db.execute("UPDATE leads SET created='2023-01-01T09:00:00', updated='2023-01-01T09:00:00' WHERE id=?", (lid,))
                db.execute("UPDATE messages SET created='2023-01-01T09:00:00' WHERE lead_id=?", (lid,))
            db.execute("INSERT INTO gf_profiles(lead_id,outcome) VALUES (?,'won')", (ids['ganho'],))
            db.execute("INSERT INTO gf_events(lead_id,kind,mode,acquisition,created) VALUES (?,'sent','real','',?)", (ids['evento'], recent))
            db.execute("INSERT INTO gf_voice_sessions(cid,user_id,lead_id,seconds,created) VALUES ('c1',1,?,60,?)", (ids['ligacao'], recent))
            db.execute("INSERT INTO wa_receipts(connection_id,message_id,lead_id,created) VALUES ('w','m',?,?)", (ids['whatsapp'], recent))
        self.assertEqual(self.store.stale_leads(24), [self.old])

    def test_rejects_short_terms(self):
        with self.assertRaises(ValueError):
            self.store.stale_leads(5)
