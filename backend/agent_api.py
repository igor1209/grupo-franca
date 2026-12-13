"""API estreita para os agentes (/api/agent/v1). Autenticação só por Bearer token de agente.

Não usa sessão, cookie nem X-SDR-Token, e não dá acesso a /api/action nem às demais rotas.
Toda leitura e tentativa de agente identificado (inclusive negada) vai para gf_agent_audit.
Token ausente ou inválido vai só para o log de segurança: uma linha por tentativa no banco
deixaria qualquer processo sem credencial inflar a auditoria.
"""
import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import agents
from .database import sqlite3
from .security import event as security_event
from .team import TeamStore as WorkspaceStore


MAX_ID = 2 ** 62  # acima disso o SQLite recusa o inteiro (OverflowError)


def install(app, path_getter):
    router = APIRouter(prefix='/api/agent/v1')

    def run(request, fn, lid=None, action='leitura'):
        db = WorkspaceStore(path_getter()).db
        lid = lid if isinstance(lid, int) and 0 < lid <= MAX_ID else None
        try:
            try:
                agent = agents.authenticate(db, request.headers.get('authorization', ''))
            except agents.AgentError as exc:
                security_event('agent_auth', 'denied', request)
                return JSONResponse({'error': str(exc)}, exc.status)
            name = agent['agent']
            result = fn(db, agent, request)
            agents.audit(db, name, action, lid, {'path': request.url.path}, 'ok')
            if isinstance(result, tuple):
                return JSONResponse(result[0], result[1])
            return result
        except agents.AgentError as exc:
            agents.audit(db, name, action, lid, {'path': request.url.path}, f'negado {exc.status}')
            return JSONResponse({'error': str(exc)}, exc.status)
        except OverflowError:
            agents.audit(db, name, action, None, {'path': request.url.path}, 'negado 422')
            return JSONResponse({'error': 'Número fora do intervalo aceito.'}, 422)
        except sqlite3.OperationalError:
            return JSONResponse({'error': 'Banco ocupado. Tente de novo em instantes.'}, 503, headers={'Retry-After': '2'})
        except Exception as exc:
            try:
                agents.audit(db, name, action, None, {'path': request.url.path, 'erro': type(exc).__name__}, 'erro')
            except sqlite3.Error:
                pass  # o erro original importa mais que a auditoria dele
            return JSONResponse({'error': 'Erro interno.'}, 500)
        finally:
            db.close()

    @router.get('/leads')
    def leads(request: Request):
        def go(db, agent, req):
            agents.require(agent, 'leads:read')
            try:
                limit = min(max(int(req.query_params.get('limit', 50)), 1), 200)
                after = int(req.query_params.get('after', 0))
            except ValueError:
                raise agents.AgentError(422, 'limit e after devem ser números.')
            if not 0 <= after <= MAX_ID:
                raise agents.AgentError(422, 'after fora do intervalo aceito.')
            return {'leads': agents.leads_page(db, after, limit)}
        return run(request, go)

    @router.get('/leads/{lid}')
    def lead(lid: int, request: Request):
        def go(db, agent, req):
            agents.require(agent, 'leads:read')
            if not 1 <= lid <= MAX_ID:
                raise agents.AgentError(404, 'Contato não encontrado.')
            return agents.lead_view(db, lid, with_facts='facts:read' in agent['scopes'])
        return run(request, go, lid=lid)

    def parse(raw):
        try:
            return json.loads(raw)
        except ValueError:
            raise agents.AgentError(422, 'Envie JSON válido.') from None

    @router.post('/leads')
    async def create(request: Request):
        raw = await request.body()  # o security_envelope já limita o corpo a MAX_JSON_BYTES
        if len(raw) > 200_000:
            return JSONResponse({'error': 'Envio grande demais.'}, 413)
        store = WorkspaceStore(path_getter())
        try:
            def go(db, agent, req):
                # Interpreta o corpo só depois de autenticar.
                return (agents.create_leads(store, agent, parse(raw)), 201)
            return run(request, go, action='envio_leads')
        finally:
            store.db.close()

    @router.post('/proposals')
    async def propose(request: Request):
        raw = await request.body()
        try:
            body = json.loads(raw)
        except ValueError:
            body = None
        lid = body.get('lead_id') if isinstance(body, dict) else None

        def go(db, agent, req):
            if body is None:
                raise agents.AgentError(422, 'Envie JSON válido.')
            return ({'id': agents.create_proposal(db, agent, body), 'status': 'pendente'}, 201)
        return run(request, go, lid=lid if isinstance(lid, int) else None, action='proposta')

    @router.get('/proposals')
    def proposals(request: Request):
        def go(db, agent, req):
            agents.require(agent, 'leads:read')
            raw = req.query_params.get('lead_id')
            return {'proposals': agents.agent_proposals(db, agent, int(raw) if raw and raw.isdigit() else None)}
        return run(request, go)

    app.include_router(router)
