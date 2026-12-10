"""Nota confidencial: o servidor só guarda e devolve texto cifrado no navegador."""
import base64
import os
import unittest

from backend.tests import test_team


def b64(n):
    return base64.b64encode(os.urandom(n)).decode()


class SecretNoteTests(unittest.TestCase):
    # Reaproveita só o preparo da equipe (gerente, Ana e Bia com um contato cada), sem herdar os testes dela.
    setUp, tearDown, post, state, add_user = (test_team.TeamAPITests.setUp, test_team.TeamAPITests.tearDown,
        test_team.TeamAPITests.post, test_team.TeamAPITests.state, test_team.TeamAPITests.add_user)

    def setup_vault(self, client=None):
        return self.post(client or self.manager, {'action': 'gf_secret_setup', 'salt': b64(16), 'check': b64(60)})

    def test_only_manager_creates_the_vault_once(self):
        self.assertEqual(self.setup_vault(self.ana).status_code, 403)
        self.assertEqual(self.setup_vault().status_code, 200)
        self.assertEqual(self.setup_vault().status_code, 400)
        vault = self.state(self.ana)['secret_vault']
        self.assertEqual(len(base64.b64decode(vault['salt'])), 16)
        self.assertIn('check', vault)

    def test_note_is_stored_as_given_and_scoped_to_the_lead_owner(self):
        self.setup_vault()
        sealed = b64(80)
        self.assertEqual(self.post(self.ana, {'action': 'gf_secret_note', 'id': self.la, 'ct': sealed}).status_code, 200)
        self.assertEqual(self.state(self.ana)['secret_notes'], {str(self.la): sealed})
        self.assertEqual(self.state(self.manager)['secret_notes'], {str(self.la): sealed})
        self.assertEqual(self.state(self.bia)['secret_notes'], {})
        self.assertEqual(self.post(self.bia, {'action': 'gf_secret_note', 'id': self.la, 'ct': b64(80)}).status_code, 403)
        self.assertEqual(self.post(self.ana, {'action': 'gf_secret_note', 'id': self.la, 'ct': ''}).status_code, 200)
        self.assertEqual(self.state(self.ana)['secret_notes'], {})

    def test_rejects_plain_text_oversize_and_missing_vault(self):
        self.assertEqual(self.post(self.ana, {'action': 'gf_secret_note', 'id': self.la, 'ct': b64(80)}).status_code, 400)
        self.setup_vault()
        for bad in ('texto aberto, sem cifra', b64(10), b64(70000), 123):
            self.assertEqual(self.post(self.ana, {'action': 'gf_secret_note', 'id': self.la, 'ct': bad}).status_code, 400, bad)

    def test_lead_deletion_and_vault_reset_remove_notes(self):
        self.setup_vault()
        self.post(self.ana, {'action': 'gf_secret_note', 'id': self.la, 'ct': b64(80)})
        self.post(self.bia, {'action': 'gf_secret_note', 'id': self.lb, 'ct': b64(80)})
        self.assertEqual(self.post(self.manager, {'action': 'gf_lead_delete', 'id': self.la, 'confirm': True}).status_code, 200)
        self.assertEqual(list(self.state(self.manager)['secret_notes']), [str(self.lb)])
        self.assertEqual(self.post(self.ana, {'action': 'gf_secret_reset', 'confirm': True}).status_code, 403)
        self.assertEqual(self.post(self.manager, {'action': 'gf_secret_reset'}).status_code, 400)
        self.assertEqual(self.post(self.manager, {'action': 'gf_secret_reset', 'confirm': True}).status_code, 200)
        state = self.state(self.manager)
        self.assertEqual(state['secret_notes'], {})
        self.assertIsNone(state['secret_vault'])

