"""Local FastAPI application. Run from the project root with python iniciar.py."""
import json
import hashlib
import http.client
import imaplib
import os
import secrets
import sys
from .database import sqlite3, connect
import threading
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from urllib.parse import urlsplit

from .core import PHASES, now
from .commercial import GrowthService as CommercialService
from .team import TeamStore as WorkspaceStore, AccessError, Throttled, Saturated, authorize, scoped_state, password_hash, verify_password
from .commercial import RUNTIME
from . import whatsapp, google_accounts, calendar_view, agents, agent_api, captura
from .voice.api import install as install_voice_api
from .voice.live import install as install_live_voice
from .security import (LOCAL_ORIGINS, PUBLIC_ORIGIN, MAX_JSON_BYTES, apply_headers, client_key, recent_alerts, event as security_event,
                       limited, new_request_id, origin_allowed, session_key)
from . import mfa, secret_notes

ROOT = Path(__file__).resolve().parent.parent
BASE = Path(os.getenv('GF_SDR_DATA_DIR') or Path(os.getenv('LOCALAPPDATA', str(Path.home()))) / 'GrupoFrancaSDR')
DB = BASE / 'sdr.sqlite3'
DIST = ROOT / 'frontend' / 'dist'
TOKEN = secrets.token_urlsafe(32)
service = CommercialService()
wa_bridge = whatsapp.Bridge(ROOT, BASE, DB)
wa_lock = threading.Lock()
# Ação espera a anterior terminar (e-mail/Google levam até ~25 s) em vez de falhar na hora.
ACTION_WAIT = 25
BUSY = {'error':'Há uma operação em andamento. Tente de novo em instantes.'}

def prune_backups(folder, keep=10):
    """Startup backups only; the names sort by timestamp, so the oldest come first."""
    for old in sorted(folder.glob('antes_react_*.sqlite3'))[:-keep]:
        old.unlink()

@asynccontextmanager
async def lifespan(app):
    BASE.mkdir(parents=True, exist_ok=True)
    wa_bridge.base, wa_bridge.db = BASE, DB
    if DB.exists():
        backup = BASE / 'backups' / ('antes_react_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.sqlite3')
        backup.parent.mkdir(mode=0o700,exist_ok=True)
        with connect(DB) as source, connect(backup) as target:
            source.backup(target)
        backup.chmod(0o600)
        prune_backups(backup.parent)
    with_store = WorkspaceStore(DB)
    if not mfa.enabled() and with_store.db.execute('SELECT 1 FROM team_mfa LIMIT 1').fetchone():
        with_store.db.close()
        # Sem a chave, o MFA se desligaria calado e a senha bastaria para entrar.
        raise RuntimeError('Há autenticadores cadastrados, mas a chave de MFA (GF_SECURITY_MFA_KEY ou private/mfa.key) não foi carregada. Painel não iniciado.')
    with with_store.db:
        with_store.db.execute("UPDATE gf_mail SET status='unknown',error='O processo foi interrompido durante o envio. Confira a caixa de e-mail antes de reconciliar.' WHERE status='sending'")
    whatsapp.schema(with_store)
    with_store.prune_logs()
    with with_store.db:
        with_store.db.execute("UPDATE wa_sends SET status='unknown',error='Processo interrompido durante o envio. Confira no WhatsApp antes de repetir.' WHERE status='sending'")
    restore_ids = [r[0] for r in with_store.db.execute('SELECT id FROM wa_connections WHERE reconnect=1')]
    with_store.db.close()
    def restore_whatsapp():
        for cid in restore_ids:
            try: wa_bridge.call('connect',cid)
            except ValueError: break
    restore_worker=threading.Thread(target=restore_whatsapp,daemon=True)
    restore_worker.start()
    stop = threading.Event()
    worker = threading.Thread(target=service.worker,args=(lambda:DB,stop),daemon=True)
    worker.start()
    try:
        yield
    finally:
        stop.set()
        RUNTIME.automation['enabled'] = False
        worker.join(timeout=1)
        restore_worker.join(timeout=1)
        wa_bridge.stop()

from fastapi.exceptions import RequestValidationError


async def invalid_request(request, exc):
    return JSONResponse({'error':'Parâmetros inválidos.'},422)


app = FastAPI(title='Grupo França Comercial', version='1.8.1', lifespan=lifespan,
              docs_url=None, redoc_url=None, openapi_url=None,
              exception_handlers={RequestValidationError: invalid_request})
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', '[::1]'] + ([urlsplit(PUBLIC_ORIGIN).hostname] if PUBLIC_ORIGIN else []))

@app.middleware('http')
async def local_session(request: Request, call_next):
    if request.url.path.startswith('/api'):
        origin = request.headers.get('origin')
        if origin and origin not in LOCAL_ORIGINS:
            return JSONResponse({'error':'Origem não permitida.'},403)
        if request.url.path.startswith('/api/agent/'):
            return await call_next(request)  # agentes: autenticação própria por Bearer token (agent_api.py)
        if request.url.path != '/api/session' and request.headers.get('x-sdr-token') != TOKEN:
            return JSONResponse({'error':'Sessão expirada. Atualize a página.'},403)
        if request.method == 'POST':
            try: size = int(request.headers.get('content-length','0'))
            except ValueError: size = 0
            if not 0 < size <= MAX_JSON_BYTES:
                return JSONResponse({'error':'Solicitação muito grande ou inválida.'},413)
        if request.url.path != '/api/session' and not request.url.path.startswith('/api/auth/'):
            def lookup(cookie, touch):
                store = WorkspaceStore(DB)
                try: return store.current_user(cookie, touch=touch)
                finally: store.db.close()
            # Abrir o banco cifrado bloqueia: fora do laço de eventos, senão cada requisição trava as outras.
            user = await run_in_threadpool(lookup, request.cookies.get('gf_session',''),
                                           request.headers.get('x-sdr-background')!='1')
            if not user:
                return JSONResponse({'error':'Entre na sua conta para continuar.'},401)
            if user['must_change']:
                return JSONResponse({'error':'Altere sua senha antes de continuar.'},403)
            request.state.user = user
    response = await call_next(request)
    if request.url.path == '/oauth/google/callback':
        request.scope['query_string'] = b''
    return response


@app.middleware('http')
async def security_envelope(request: Request, call_next):
    """Apply controls to successful responses and early authorization failures alike."""
    request.state.request_id = new_request_id()
    path = request.url.path
    if path.startswith('/api/'):
        if request.method == 'POST':
            if not origin_allowed(request.headers.get('origin')) or not origin_allowed(request.headers.get('referer')):
                security_event('origin', 'denied', request)
                return apply_headers(request, JSONResponse({'error':'Origem não permitida.'},403))
            if request.headers.get('content-type','').split(';',1)[0].strip().lower() != 'application/json':
                return apply_headers(request, JSONResponse({'error':'Envie JSON com Content-Type application/json.'},415))
            total, chunks = 0, []
            async for chunk in request.stream():
                total += len(chunk)
                if total > MAX_JSON_BYTES:
                    security_event('payload', 'blocked', request)
                    return apply_headers(request, JSONResponse({'error':'Solicitação muito grande.'},413))
                chunks.append(chunk)
            request._body = b''.join(chunks)
        if path.startswith('/api/auth/'):
            operation=path.rsplit('/',1)[-1]
            limit, window = {'login':(24,300),'setup':(5,3600),'password':(10,300)}.get(operation,(30,60))
            # Nome desconhecido cai num balde só: inventar nomes não cria limites novos.
            known = operation in {'login','setup','password','logout','mfa-start','mfa-confirm','mfa-verify','mfa-reset','sessions','revoke-session'}
            blocked=limited(request,'auth:'+(operation if known else 'other'),client_key(request,DB),limit,window)
        elif path == '/api/action':
            # Por sessão e também por IP: trocar o cookie não escapa do limite.
            blocked=(limited(request,'action',session_key(request,DB),240,60)
                     or limited(request,'action-ip',client_key(request,DB),480,60))
        elif path.startswith('/api/agent/'):
            # Balde próprio: agente com defeito (ou processo sem credencial) não derruba o painel no mesmo IP.
            blocked=limited(request,'agent',client_key(request,DB),120,60)
        elif path.startswith('/api/whatsapp/'):
            blocked=(limited(request,'whatsapp',session_key(request,DB),30,60)
                     or limited(request,'whatsapp-ip',client_key(request,DB),60,60))
        else:
            blocked=limited(request,'read',client_key(request,DB),300,60)
        if blocked:
            return apply_headers(request, blocked)
    elif path == '/oauth/google/callback':
        blocked=limited(request,'oauth',client_key(request,DB),20,60)
        if blocked:
            return apply_headers(request, blocked)
    response = await call_next(request)
    return apply_headers(request, response)

# The browser voice UI and local voice panel use these routes. Keep both mounted
# on this same authenticated app so browser sessions use the existing DB/token.
install_voice_api(app, lambda: DB)
agent_api.install(app, lambda: DB)
captura.install(app, lambda: DB)
install_live_voice(app, lambda: DB, lambda: TOKEN)

@app.get('/api/session')
def session(request: Request):
    store=WorkspaceStore(DB)
    try:
        pending=None
        if mfa.enabled() and request.cookies.get('gf_mfa'):
            try: pending=mfa.pending(store,request.cookies.get('gf_mfa'))
            except ValueError: pass
        return {'token':TOKEN, 'version':'1.8.1',
                'setup_required':not bool(store.db.execute('SELECT 1 FROM team_users LIMIT 1').fetchone()),
                'user':store.current_user(request.cookies.get('gf_session','')),
                'mfa_enabled':mfa.enabled(), 'mfa_pending':bool(pending),
                'mfa_setup':bool(pending and not store.db.execute(
                    'SELECT 1 FROM team_mfa WHERE user_id=? AND enabled=1',(pending['user_id'],)).fetchone())}
    finally: store.db.close()

@app.get('/healthz')
def healthz():
    """Local readiness probe; reveals no database path or operational data."""
    try:
        with connect(f'file:{DB}?mode=ro',uri=True,timeout=1) as db:
            if db.execute('SELECT 1').fetchone()[0] != 1:
                raise sqlite3.Error('unavailable')
    except (sqlite3.Error, OSError):
        return JSONResponse({'status':'unavailable'},503)
    return {'status':'ok'}

@app.post('/api/auth/{operation}')
def authentication(operation: str, data: dict, request: Request):
    store=WorkspaceStore(DB)
    try:
        if operation=='mfa-start':
            result=mfa.begin_enrollment(store,request.cookies.get('gf_mfa',''))
            security_event('mfa_enrollment','started',request)
            return JSONResponse(result)
        if operation in ('mfa-confirm','mfa-verify'):
            uid,codes,method=mfa.complete(store,request.cookies.get('gf_mfa',''),
                                          data.get('code'),enrollment=operation=='mfa-confirm')
            cookie=store.session(uid,mfa_verified=True,user_agent=request.headers.get('user-agent',''))
            response=JSONResponse({'ok':True,'user':store.current_user(cookie),
                                   'recovery_codes':codes})
            response.delete_cookie('gf_mfa',path='/')
            response.set_cookie('gf_session',cookie,httponly=True,samesite='strict',
                                max_age=12*3600,path='/',secure=request.url.scheme=='https')
            security_event('mfa_login',method,request,uid)
            return response
        if operation=='mfa-reset':
            user=store.current_user(request.cookies.get('gf_session',''))
            if not user:
                return JSONResponse({'error':'Entre novamente para alterar o autenticador.'},401)
            pending,_=mfa.reset(store,user['id'],data.get('current_password'),data.get('code'))
            response=JSONResponse({'mfa_required':True,'mfa_setup':True})
            response.delete_cookie('gf_session',path='/')
            response.set_cookie('gf_mfa',pending,httponly=True,samesite='strict',
                                max_age=300,path='/',secure=request.url.scheme=='https')
            security_event('mfa_reset','success',request,user['id'])
            return response
        if operation in ('sessions','revoke-session'):
            user=store.current_user(request.cookies.get('gf_session',''))
            if not user:
                return JSONResponse({'error':'Entre novamente.'},401)
            if operation=='sessions':
                return JSONResponse({'sessions':store.sessions_for(user,request.cookies.get('gf_session',''))})
            store.revoke_session(user,data.get('id'))
            response=JSONResponse({'ok':True})
            if data.get('id')==hashlib.sha256(request.cookies.get('gf_session','').encode()).hexdigest()[:24]:
                response.delete_cookie('gf_session',path='/')
            security_event('session_revoke','success',request,user['id'])
            return response
        if operation=='setup':
            if mfa.blocked(): raise AccessError(mfa.BLOCKED)
            uid=store.setup(data.get('password'))
        elif operation=='login':
            uid=store.login(data.get('username'),data.get('password'),request.client.host if request.client else 'local')
        elif operation=='logout':
            with store.db:
                store.db.execute('DELETE FROM team_sessions WHERE token=?',(hashlib.sha256(request.cookies.get('gf_session','').encode()).hexdigest(),))
                # Sair da tela do código também descarta o desafio MFA pendente.
                store.db.execute('DELETE FROM team_mfa_challenges WHERE token=?',(hashlib.sha256(request.cookies.get('gf_mfa','').encode()).hexdigest(),))
            response=JSONResponse({'ok':True})
            response.delete_cookie('gf_session',path='/')
            response.delete_cookie('gf_mfa',path='/')
            security_event('logout','success',request)
            return response
        elif operation=='password':
            user=store.current_user(request.cookies.get('gf_session',''))
            if not user: return JSONResponse({'error':'Entre novamente.'},401)
            row=store.db.execute('SELECT password FROM team_users WHERE id=?',(user['id'],)).fetchone()
            if not verify_password(data.get('current_password'),row['password']): raise ValueError('Senha atual inválida.')
            if data.get('password')==data.get('current_password'): raise ValueError('A nova senha precisa ser diferente da atual.')
            encoded=password_hash(data.get('password'))
            with store.db:
                store.db.execute('UPDATE team_users SET password=?,must_change=0 WHERE id=?',(encoded,user['id']))
                store.db.execute('DELETE FROM team_sessions WHERE user_id=?',(user['id'],))
            uid=user['id']
            security_event('password_change','success',request,uid)
        else: return JSONResponse({'error':'Operação inválida.'},404)
        pending=mfa.challenge(store,uid) if operation!='password' else None
        if pending:
            challenge,setup=pending
            response=JSONResponse({'mfa_required':True,'mfa_setup':setup})
            response.delete_cookie('gf_session',path='/')
            response.set_cookie('gf_mfa',challenge,httponly=True,samesite='strict',
                                max_age=300,path='/',secure=request.url.scheme=='https')
            security_event(operation,'mfa_pending',request,uid)
            return response
        cookie=store.session(uid,mfa_verified=operation=='password' and mfa.enabled(),
                             user_agent=request.headers.get('user-agent',''))
        response=JSONResponse({'ok':True,'user':store.current_user(cookie)})
        response.set_cookie('gf_session',cookie,httponly=True,samesite='strict',max_age=12*3600,path='/',secure=request.url.scheme=='https')
        security_event(operation,'success',request,uid)
        return response
    except Throttled as exc:
        security_event(operation,'denied',request)
        return JSONResponse({'error':str(exc)},429,headers={'Retry-After':'900'})
    except Saturated as exc:
        return JSONResponse({'error':str(exc)},503,headers={'Retry-After':'5'})
    except AccessError as exc:
        security_event(operation,'denied',request)
        return JSONResponse({'error':str(exc)},401)
    except (ValueError,TypeError) as exc:
        if operation.startswith('mfa-'): security_event(operation,'denied',request)
        return JSONResponse({'error':str(exc)},400)
    except sqlite3.IntegrityError: return JSONResponse({'error':'Conta já cadastrada.'},409)
    except Exception as exc:
        print(f'erro interno em /api/auth/{operation}: {type(exc).__name__}',file=sys.stderr)  # só o tipo: a mensagem pode ter dados
        return JSONResponse({'error':'Erro interno. Tente de novo; se repetir, avise o administrador.'},500)
    finally: store.db.close()

@app.get('/oauth/google/callback')
def google_callback(code: str = '', state: str = '', error: str = ''):
    store = WorkspaceStore(DB)
    try:
        # Sem a trava global: finish usa transação própria, e um flood aqui não pode travar as ações.
        google_accounts.Vault(store).finish(code, state, error)
        return HTMLResponse('<!doctype html><html lang="pt-BR"><meta charset="utf-8"><title>Grupo França</title><body style="background:#0b0b0b;color:#eee;font:16px sans-serif;padding:40px"><h1>Google Calendar autorizado.</h1><p>Feche esta aba e atualize os dados na plataforma para testar a conexão.</p><a style="color:#8ab4ff" href="/">Voltar à plataforma</a></body></html>')
    except Exception:
        return HTMLResponse('<!doctype html><html lang="pt-BR"><meta charset="utf-8"><body><h1>Autorização não concluída.</h1><p>Volte à plataforma e inicie a conexão novamente. Use a mesma conta Google das suas reservas e conceda as permissões de agenda. Se o problema persistir, peça ao administrador para conferir a integração.</p></body></html>', status_code=400)
    finally:
        store.db.close()

@app.get('/api/state')
def state(request: Request):
    store = WorkspaceStore(DB)
    try:
        google_accounts.bind(store,request.state.user)
        result=scoped_state(store,request.state.user)
        result.update(config=store.config(),phases=PHASES,now=now().isoformat(),
                      key_ready=bool(service.key or os.getenv('OPENAI_API_KEY')) if request.state.user['role']=='manager' else False)
        if request.state.user['role']=='manager': result['security_alerts']=recent_alerts()
        from .voice.config import TELEPHONY_HOLD
        result['telephony_hold']=TELEPHONY_HOLD  # painel esconde discador e discagem enquanto a telefonia está desligada
        # ETag sem o relógio: nada mudou = 304 sem corpo (a atualização automática não rebaixa tudo).
        clock=result.pop('now')
        body=JSONResponse(result).body  # serializa uma vez só; "now" entra no fim, fora do ETag
        tag='"'+hashlib.sha256(body).hexdigest()[:20]+'"'
        if request.headers.get('if-none-match')==tag:
            return Response(status_code=304,headers={'ETag':tag,'X-SDR-Now':clock})
        body=body[:-1]+(b',' if len(body)>2 else b'')+b'"now":'+json.dumps(clock).encode()+b'}'
        return Response(body,media_type='application/json',headers={'ETag':tag})
    finally: store.db.close()

@app.get('/api/calendar')
def calendar_events(start: str, end: str, request: Request):
    store=WorkspaceStore(DB)
    try:
        user=request.state.user
        if user['role']!='manager' and 'book' not in user['permissions']: raise AccessError('Seu perfil não tem permissão para acessar a agenda.')
        google_accounts.bind(store,user)
        return calendar_view.events(store,user,start,end)
    except AccessError as exc: return JSONResponse({'error':str(exc)},403)
    except ValueError as exc: return JSONResponse({'error':str(exc)},400)
    finally: store.db.close()

@app.get('/api/contact')
def contact(id: int, request: Request):
    store = WorkspaceStore(DB)
    try:
        try:
            if not store.lead(id): raise AccessError()
            store.require_lead(request.state.user,id)
        except AccessError:  # carteira alheia responde igual a inexistente: não revela quais IDs existem
            return JSONResponse({'error':'Contato não encontrado.'},404)
        return {'lead':store.lead(id),'messages':store.messages(id),'summary':store.summary(id),
                'meeting':next((m for m in store.meetings() if m['lead_id']==id),None)}
    finally: store.db.close()

@app.post('/api/action')
def action(data: dict, request: Request):
    user=request.state.user
    if data.get('action')=='gf_automation' and data.get('enabled') is False and user['role']=='manager':
        RUNTIME.automation['enabled']=False
        audit_store=WorkspaceStore(DB)
        try: audit_store.audit(user,'gf_automation',None,{'enabled':False})
        finally: audit_store.db.close()
        return {'ok':True}
    if not service.lock.acquire(timeout=ACTION_WAIT):
        return JSONResponse(BUSY,503,headers={'Retry-After':'2'})
    store=None
    try:
        store=WorkspaceStore(DB)
        authorize(store,user,data)
        kind=data.get('action','')
        if kind in ('gf_secret_setup','gf_secret_reset','gf_secret_note'):
            return secret_notes.act(store,user,data)
        if kind in ('gf_proposal_approve','gf_proposal_reject'):  # só gerente: authorize() já barra vendedor
            return agents.decide(store.db, user, int(data.get('proposal') or 0), kind=='gf_proposal_approve', str(data.get('motivo','')))
        vault=google_accounts.bind(store,user)
        if kind=='gf_google_config':
            vault.configure(data)
            return {'ok':True}
        if kind=='gf_google_authorize':
            return {'url':vault.begin(user,request.cookies.get('gf_session',''))}
        if kind=='gf_google_forget':
            vault.disconnect(user['id'])
            return {'ok':True}
        if kind=='gf_connection_test' and data.get('kind')=='google':
            store.calendar().request()
            grant=vault.read('user:'+str(user['id']))
            grant['checked']=now().isoformat()
            vault.write('user:'+str(user['id']),grant)
            return {'ok':True}
        if kind in ('gf_book','cancel','gf_calendar_save','gf_calendar_cancel'):
            google_accounts.guard_lead_calendar(store,int(data.get('id') or 0))
        if kind in ('gf_calendar_save','gf_calendar_cancel'):
            lid=int(data.get('id') or 0)
            if data.get('sync') is True and not store.credentials.ready('google'): raise ValueError('Conecte sua agenda antes de enviar ao Google.')
            result=service.execute(store,{**data,'action':'gf_book' if kind=='gf_calendar_save' else 'cancel'})
            if data.get('sync') is True:
                result={**result,**store.sync_calendar(lead_id=lid)}
            store.audit(user,kind,lid,{'sync':data.get('sync') is True})
            return result
        if kind=='team_management':
            return store.management(data.get('start'),data.get('end'))
        if kind.startswith('team_user_'):
            return store.manage_user(user,data)
        if kind=='team_assign_many':
            return store.assign_many(user,data.get('ids'),int(data.get('user_id',0)))
        if kind=='team_assign':
            lid=int(data.get('id',0))
            store.assign(lid,int(data.get('user_id',0)))
            store.audit(user,kind,lid,{'user_id':data['user_id']})
            return {'ok':True}
        if kind=='gf_lead_export':
            return store.export_lead(user,int(data.get('id') or 0))
        if kind=='gf_lead_delete':
            if data.get('confirm') is not True: raise ValueError('Confirme a exclusão para continuar.')
            return store.delete_lead(user,int(data.get('id') or 0))
        if kind=='team_move':
            lid=int(data.get('id',0))
            if not store.lead(lid): raise ValueError('Contato não encontrado.')
            return store.move(user,lid,data.get('stage'),data.get('reason'))
        if kind=='gf_metrics':
            return store.metrics(str(data.get('start','')),str(data.get('end','')),str(data.get('source','')),
                                 None if user['role']=='manager' else store.visible_ids(user))
        if kind=='gf_outcome':
            lid=int(data.get('id',0))
            if not store.lead(lid): raise ValueError('Contato não encontrado.')
            outcome=data.get('outcome')
            if outcome not in ('open','won','lost'): raise ValueError('Resultado inválido.')
            current_stage=store.stage(store.lead(lid))
            next_stage=outcome if outcome!='open' else ('contacted' if current_stage in ('won','lost') else current_stage)
            # Etapa e motivo na mesma transação; sem a chave "reason", o motivo salvo fica.
            return store.move(user,lid,next_stage,data.get('reason'))
        if kind in ('create','gf_import_commit') or (kind=='gf_profile' and not data.get('id')):
            owner_id=int(data.get('owner_id') or user['id'])
            if user['role']!='manager' and owner_id!=user['id']: raise AccessError('Somente o gerente pode atribuir contatos a outro usuário.')
            if not store.db.execute('SELECT 1 FROM team_users WHERE id=? AND active=1',(owner_id,)).fetchone(): raise ValueError('Selecione um responsável ativo.')
            store.request_owner_id=owner_id
        # A fixed own agent; the manager may edit its approved texts and schedule.
        if kind=='config': data={**data,'provider':'França IA'}
        if kind=='gf_profile' and user['role']!='manager':
            data={**data,'owner':user['name']}
        store.viewer=user
        result=service.execute(store,data)
        if kind in ('create','gf_profile') and result.get('id'):
            lid=int(result['id'])
            if not data.get('id'): store.assign(lid,getattr(store,'request_owner_id',user['id']))
            else:
                assigned=store.db.execute('SELECT user_id FROM team_assignments WHERE lead_id=?',(lid,)).fetchone()
                if assigned:
                    row=store.db.execute('SELECT active,name FROM team_users WHERE id=?',(assigned[0],)).fetchone()
                    with store.db: store.db.execute('UPDATE lead_meta SET owner=? WHERE lead_id=?',(row['name'],lid))
        if kind=='gf_import_preview':
            with store.db: store.db.execute('INSERT INTO team_imports VALUES (?,?)',(result['batch'],user['id']))
            if user['role']!='manager':
                for row in result['rows']:
                    if row['status']=='duplicate': row['reason']='Contato duplicado na base.'
        if kind=='gf_import_commit':
            for lid in result.get('ids',[]):
                existing=store.db.execute('SELECT 1 FROM team_assignments WHERE lead_id=?',(lid,)).fetchone()
                if not existing: store.assign(lid,getattr(store,'request_owner_id',user['id']))
        lid=int(data.get('id') or result.get('id') or 0) or None
        if data.get('mail'):
            row=store.db.execute('SELECT lead_id FROM gf_mail WHERE id=?',(str(data['mail']),)).fetchone()
            if row: lid=row[0]
        if kind not in ('gf_ai_test','gf_slots','gf_ai_export','gf_import_preview'):
            store.audit(user,kind,lid,{'simulation':kind in ('send','retry')})
        with store.db:
            store.db.execute("UPDATE cadence_runs SET status='cancelled' WHERE status='active' AND lead_id IN (SELECT id FROM leads WHERE blocked=1)")
        return result
    except AccessError as exc:
        return JSONResponse({'error':str(exc)},403)
    except sqlite3.IntegrityError:
        return JSONResponse({'error':'Cadastro duplicado ou operação em conflito.'},409)
    except sqlite3.OperationalError as exc:
        if 'locked' in str(exc) or 'busy' in str(exc):
            return JSONResponse(BUSY,503,headers={'Retry-After':'2'})
        return JSONResponse({'error':'Não foi possível concluir a operação.'},400)
    except OverflowError:  # id acima do inteiro do SQLite
        return JSONResponse({'error':'Número fora do intervalo aceito.'},400)
    except (ValueError,KeyError,TypeError,sqlite3.Error) as exc:
        return JSONResponse({'error':str(exc) if isinstance(exc,ValueError) else 'Não foi possível concluir a operação.'},400)
    except (OSError,imaplib.IMAP4.error,http.client.HTTPException):
        return JSONResponse({'error':'Falha na conexão externa. Confira a configuração e tente novamente.'},502)
    except Exception as exc:
        print(f'erro interno em /api/action ({data.get("action")!r}): {type(exc).__name__}',file=sys.stderr)  # só o tipo: a mensagem pode ter dados
        return JSONResponse({'error':'Erro interno. Tente de novo; se repetir, avise o administrador.'},500)
    finally:
        if store: store.db.close()
        service.lock.release()

if DIST.exists():
    app.mount('/assets',StaticFiles(directory=DIST/'assets'),name='assets')

@app.get('/')
def home():
    if not (DIST/'index.html').exists():
        return JSONResponse({'error':'Interface não compilada. Execute npm run build na pasta frontend.'},503)
    return FileResponse(DIST/'index.html',headers={'Cache-Control':'no-store'})

@app.get('/api/whatsapp')
def whatsapp_connections(request: Request):
    store=WorkspaceStore(DB)
    try: return whatsapp.listing(store,request.state.user,wa_bridge)
    finally: store.db.close()

@app.post('/api/whatsapp/{op}')
def whatsapp_action(op: str, data: dict, request: Request):
    if not wa_lock.acquire(blocking=False):
        return JSONResponse({'error':'Há uma operação de WhatsApp em andamento. Aguarde.'},409)
    acquired=False
    store=None
    try:
        acquired=service.lock.acquire(timeout=ACTION_WAIT)
        if not acquired: return JSONResponse(BUSY,503,headers={'Retry-After':'2'})
        store=WorkspaceStore(DB)
        return whatsapp.operation(store,request.state.user,wa_bridge,op,data)
    except AccessError as exc: return JSONResponse({'error':str(exc)},403)
    except (ValueError,TypeError,KeyError) as exc: return JSONResponse({'error':str(exc)},400)
    except sqlite3.Error: return JSONResponse({'error':'Não foi possível salvar a operação. Atualize e confira o status.'},409)
    finally:
        if store: store.db.close()
        if acquired: service.lock.release()
        wa_lock.release()
