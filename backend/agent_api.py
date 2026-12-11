"""API estreita para os agentes (/api/agent/v1). Autenticação só por Bearer token de agente.

Não usa sessão, cookie nem X-SDR-Token, e não dá acesso a /api/action nem às demais rotas.
Toda leitura e tentativa (inclusive negada) vai para gf_agent_audit.
"""
import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import agents
from .team import TeamStore as WorkspaceStore


def install(app, path_getter):
    router = APIRouter(prefix='/api/agent/v1')

    def run(request, fn, lid=None, action='leitura'):
        db = WorkspaceStore(path_getter()).db
        name = 'desconhecido'  # token não identificado: a tentativa fica registrada sem nome de agente
        try:
            agent = agents.authenticate(db, request.headers.get('authorization', ''))
            name = agent['agent']
            result = fn(db, agent, request)
            agents.audit(db, name, action, lid, {'path': request.url.path}, 'ok')
            if isinstance(result, tuple):
                return JSONResponse(result[0], result[1])
            return result
        except agents.AgentError as exc:
            agents.audit(db, name, action, lid, {'path': request.url.path}, f'negado {exc.status}')
            return JSONResponse({'error': str(exc)}, exc.status)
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
            return {'leads': agents.leads_page(db, after, limit)}
        return run(request, go)

    @router.get('/leads/{lid}')
    def lead(lid: int, request: Request):
        def go(db, agent, req):
            agents.require(agent, 'leads:read')
            return agents.lead_view(db, lid, with_facts='facts:read' in agent['scopes'])
        return run(request, go, lid=lid)

    @router.post('/leads')
    async def create(request: Request):
        raw = b''
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > 200_000:  # o middleware não limita o corpo das rotas de agente
                return JSONResponse({'error': 'Envio grande demais.'}, 413)
        try:
            body = json.loads(raw)
        except ValueError:
            return JSONResponse({'error': 'Envie JSON válido.'}, 422)
        store = WorkspaceStore(path_getter())
        try:
            def go(db, agent, req):
                return (agents.create_leads(store, agent, body), 201)
            return run(request, go, action='envio_leads')
        finally:
            store.db.close()

    @router.post('/proposals')
    async def propose(request: Request):
        try:
            body = await request.json()
        except ValueError:
            return JSONResponse({'error': 'Envie JSON válido.'}, 422)
        lid = body.get('lead_id') if isinstance(body, dict) else None

        def go(db, agent, req):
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
