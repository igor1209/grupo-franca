from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend import main
from backend.core import Store

class MigrationAPITests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.base=Path(self.temp.name)
        old=Store(self.base/'sdr.sqlite3')
        self.lid=old.create('Contato antigo','Empresa antiga','old@example.test')
        old.message(self.lid,'user','Mensagem anterior preservada')
        old.message(self.lid,'human','Resposta antiga')
        old.db.close()
        self.patches=[patch.object(main,'BASE',self.base),patch.object(main,'DB',self.base/'sdr.sqlite3')]
        for p in self.patches:p.start()
        self.client=TestClient(main.app,base_url='http://127.0.0.1:8780')
        self.client.__enter__()
        self.headers={'X-SDR-Token':self.client.get('/api/session').json()['token']}
        self.client.post('/api/auth/setup',json={'password':'Test.Manager.2030'},headers=self.headers)
    def tearDown(self):
        self.client.__exit__(None,None,None)
        for p in self.patches:p.stop()
        self.temp.cleanup()
    def post(self,data):return self.client.post('/api/action',json=data,headers=self.headers)
    def state(self):return self.client.get('/api/state',headers=self.headers).json()
    def test_action_waits_for_a_short_busy_lock_and_says_busy_with_503(self):
        import threading,time
        main.service.lock.acquire()
        threading.Timer(0.5,main.service.lock.release).start()
        self.assertEqual(self.post({'action':'notes','id':self.lid,'notes':'x','followup':''}).status_code,200)
        main.service.lock.acquire()
        try:
            with patch.object(main,'ACTION_WAIT',0.1):
                busy=self.post({'action':'notes','id':self.lid,'notes':'x','followup':''})
        finally: main.service.lock.release()
        self.assertEqual(busy.status_code,503)
        self.assertTrue(busy.headers['retry-after'])

    def test_locked_database_is_503_and_bad_query_param_is_json_error(self):
        with patch.object(main.WorkspaceStore,'lead',side_effect=main.sqlite3.OperationalError('database is locked')):
            busy=self.post({'action':'notes','id':self.lid,'notes':'x','followup':''})
        self.assertEqual(busy.status_code,503)
        self.assertTrue(busy.headers['retry-after'])
        bad=self.client.get('/api/contact',params={'id':'x'},headers=self.headers)
        self.assertEqual(bad.status_code,422)
        self.assertIn('error',bad.json())

    def test_login_hash_saturation_is_503(self):
        from backend import team
        with patch.object(team,'HASH_WAIT',0), patch.object(team.HASHING,'acquire',return_value=False):
            r=self.client.post('/api/auth/login',json={'username':'admin','password':'x'},headers=self.headers)
        self.assertEqual(r.status_code,503)

    def test_old_data_and_backup_preserved(self):
        self.assertEqual(self.state()['leads'][0]['company'],'Empresa antiga')
        contact=self.client.get('/api/contact',params={'id':self.lid},headers=self.headers).json()
        self.assertIn('Mensagem anterior preservada',[m['text'] for m in contact['messages']])
        backups=list((self.base/'backups').glob('*.sqlite3'))
        self.assertEqual(len(backups),1)
        with closing(sqlite3.connect(backups[0])) as db, db:
            self.assertEqual(db.execute('select count(*) from leads').fetchone()[0],1)
    def test_session_host_and_origin(self):
        self.assertEqual(self.client.get('/api/state').status_code,403)
        self.assertEqual(self.client.get('/api/session',headers={'Host':'attacker.test'}).status_code,400)
        self.assertEqual(self.client.post('/api/action',json={'action':'create','name':'x'},headers={**self.headers,'Origin':'https://attacker.test'}).status_code,403)

    def test_conversation_and_booking_flow(self):
        r=self.post({'action':'create','name':'Ana','company':'Empresa Nova'})
        self.assertEqual(r.status_code,200)
        lid=r.json()['id']
        for text in ['sim','Não conseguimos captar clientes além das indicações.','Queremos aumentar a aquisição de clientes.','Nos próximos três meses','sim','1','sim']:
            r=self.post({'action':'send','id':lid,'text':text})
            self.assertEqual(r.status_code,200,r.text)
        lead=next(l for l in self.state()['leads'] if l['id']==lid)
        self.assertEqual(lead['phase'],'booked')
        meeting=next(m for m in self.state()['meetings'] if m['lead_id']==lid)
        self.assertEqual(self.post({'action':'cancel','id':lid,'meeting':meeting['id']}).status_code,200)
    def test_cadence_edit_and_block(self):
        self.assertEqual(self.post({'action':'profile','id':self.lid,'tags':'B2B, prioridade','owner':'Pierre'}).status_code,200)
        self.assertEqual(self.post({'action':'cadence_save','name':'Fluxo de teste','steps':[{'kind':'task','text':'Pesquisar','hours':0},{'kind':'wait','text':'','hours':24}]}).status_code,200)
        cid=self.state()['workspace']['cadences'][0]['id']
        self.assertEqual(self.post({'action':'cadence_assign','id':self.lid,'cadence':cid}).status_code,200)
        self.assertEqual(self.post({'action':'cadence_assign','id':self.lid,'cadence':cid}).status_code,409)
        self.assertEqual(self.post({'action':'cadence_next','id':self.lid}).status_code,200)
        self.assertEqual(self.post({'action':'cadence_next','id':self.lid}).status_code,400)
        self.assertEqual(self.post({'action':'block','id':self.lid}).status_code,200)
        self.assertEqual(self.state()['workspace']['runs'][0]['status'],'cancelled')
        self.assertEqual(self.post({'action':'send','id':self.lid,'text':'teste'}).status_code,400)
    def test_secret_not_returned_or_persisted(self):
        r=self.post({'action':'config','key':'FAKE_TEST_SECRET'})
        self.assertEqual(r.status_code,200)
        self.assertNotIn('FAKE_TEST_SECRET',str(self.state()))
        with closing(sqlite3.connect(main.DB)) as db, db:
            self.assertNotIn('FAKE_TEST_SECRET',str(db.execute('select * from settings').fetchall()))
        main.service.key=''
    def test_invalid_input_and_duplicate(self):
        self.assertEqual(self.post({'action':'create','name':''}).status_code,400)
        self.assertEqual(self.post({'action':'create','name':'Duplicado','contact':'old@example.test'}).status_code,409)
        self.assertEqual(self.post({'action':'cadence_save','name':'Teste','steps':['invalid']}).status_code,400)
        self.assertEqual(self.post({'action':'notes','id':self.lid,'followup':'2020-01-01T10:00'}).status_code,400)
        self.assertEqual(self.client.get('/api/contact?id=999999',headers=self.headers).status_code,404)

    def test_create_action_rejects_duplicate_and_junk_contact(self):
        self.assertEqual(self.post({'action':'create','name':'Caio','contact':'(81) 98888-7777'}).status_code,200)
        self.assertEqual(self.post({'action':'create','name':'Caio 2','contact':'+55 81 98888-7777'}).status_code,409)
        self.assertEqual(self.post({'action':'create','name':'Lixo','contact':'<script>'}).status_code,400)
        self.assertEqual(self.post({'action':'create','name':'x'*161}).status_code,400)

    def test_action_with_huge_id_and_bad_mapping_returns_400(self):
        self.assertEqual(self.post({'action':'notes','id':10**30,'notes':'x'}).status_code,400)
        self.assertEqual(self.post({'action':'gf_import_preview','csv':'Nome\nAna','mapping':['x']}).status_code,400)
        self.assertEqual(self.post({'action':'gf_import_preview','csv':'Nome\nAna','mapping':{'name':5}}).status_code,400)

    def test_state_serializes_once(self):
        original,count=main.JSONResponse,[0]
        def counted(*args,**kwargs):
            count[0]+=1
            return original(*args,**kwargs)
        with patch.object(main,'JSONResponse',counted):
            r=self.client.get('/api/state',headers=self.headers)
        self.assertEqual(r.status_code,200)
        self.assertEqual(count[0],1)
        body=r.json()
        self.assertIn('now',body)
        again=self.client.get('/api/state',headers={**self.headers,'If-None-Match':r.headers['ETag']})
        self.assertEqual(again.status_code,304)

    def test_overdue_followup_does_not_block_saving_notes(self):
        with closing(sqlite3.connect(main.DB)) as db, db:
            db.execute("UPDATE leads SET followup='2020-01-01T10:00:00' WHERE id=?",(self.lid,))
        saved=self.post({'action':'notes','id':self.lid,'notes':'Ligou de volta','followup':'2020-01-01T10:00'})
        self.assertEqual(saved.status_code,200,saved.text)
        lead=next(l for l in self.state()['leads'] if l['id']==self.lid)
        self.assertEqual((lead['notes'],lead['followup']),('Ligou de volta','2020-01-01T10:00:00'))
        self.assertEqual(self.post({'action':'notes','id':self.lid,'notes':'x','followup':'2020-01-02T10:00'}).status_code,400)

    def test_pausing_automatic_mode_does_not_wait_for_network_operation_lock(self):
        main.RUNTIME.automation['enabled']=True
        main.service.lock.acquire()
        try:
            self.assertEqual(self.post({'action':'gf_automation','enabled':False}).status_code,200)
            self.assertFalse(main.RUNTIME.automation['enabled'])
        finally:
            main.service.lock.release()

class BackupRetentionTests(unittest.TestCase):
    def test_only_the_newest_backups_are_kept(self):
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            for n in range(15):(folder/f'antes_react_{n:02d}.sqlite3').write_bytes(b'x')
            (folder/'manual_do_usuario.sqlite3').write_bytes(b'x')
            main.prune_backups(folder,keep=10)
            names=sorted(f.name for f in folder.iterdir())
            self.assertEqual(names[0],'antes_react_05.sqlite3')
            self.assertEqual(len([n for n in names if n.startswith('antes_react_')]),10)
            self.assertIn('manual_do_usuario.sqlite3',names)

if __name__=='__main__': unittest.main()
