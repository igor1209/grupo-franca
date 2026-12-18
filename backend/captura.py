"""Captura pública: o formulário do site do cliente cria um contato no CRM dele (degrau 2B, tarefa 17).

Desligada por padrão. Liga com GF_CAPTURA_ORIGENS="https://site-do-cliente.com.br[,https://www...]".
Fica fora de /api: não usa sessão nem o token do painel, e nada do painel fica exposto por aqui.
Aceita só os campos do formulário, exige consentimento, tem campo anti-robô e limite de envios.
A auditoria guarda só o resultado e o site de origem, nunca o dado pessoal.
"""
import json
import os
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from .core import stamp
from .security import client_key, limited, event as security_event
from .team import TeamStore

CAMPOS = {'nome', 'telefone', 'email', 'mensagem', 'origem', 'consentimento', 'site'}
MAX_BYTES = 4096
LIMITE_IP = 5          # envios por IP por hora
LIMITE_DIA = 200       # envios por instância por dia
RESPOSTA = {'ok': True, 'mensagem': 'Recebemos seu contato. Em breve falamos com você.'}


def origens():
    allowed = set()
    for raw in os.getenv('GF_CAPTURA_ORIGENS', '').split(','):
        parts = urlsplit(raw.strip())
        # Só https://dominio, sem caminho: site do cliente publicado, nunca http nem endereço local.
        if (parts.scheme == 'https' and parts.hostname and not parts.username and parts.path in ('', '/')
                and not parts.query and parts.hostname not in {'localhost', '127.0.0.1', '::1'}):
            allowed.add('https://' + parts.netloc)
    return allowed


def cors(response, origin):
    response.headers['Access-Control-Allow-Origin'] = origin
    response.headers['Vary'] = 'Origin'
    return response


def validar(body):
    if not isinstance(body, dict):
        raise ValueError('Envie os campos do formulário.')
    extras = sorted(str(k) for k in body if k not in CAMPOS)
    if extras:
        raise ValueError('Campos não aceitos: %s.' % ', '.join(extras)[:200])
    if body.get('consentimento') is not True:
        raise ValueError('É preciso aceitar o aviso de privacidade.')
    texto = {k: body.get(k) or '' for k in CAMPOS - {'consentimento'}}
    if any(not isinstance(v, str) for v in texto.values()):
        raise ValueError('Os campos devem ser texto.')
    texto = {k: v.strip() for k, v in texto.items()}
    if not texto['nome'] or len(texto['nome']) > 120:
        raise ValueError('Informe seu nome.')
    if not texto['telefone']:
        raise ValueError('Informe seu telefone com DDD.')
    if len(texto['mensagem']) > 1000 or len(texto['origem']) > 120:
        raise ValueError('Mensagem muito longa.')
    return texto


def salvar(path, texto, origin):
    store = TeamStore(path)
    db = store.db
    try:
        if texto['site']:
            resultado, lid = 'robo', None
        else:
            notas = (f"Mensagem pelo site: {texto['mensagem'] or '(sem mensagem)'}\n"
                     f"Página/origem: {texto['origem'] or '(não informada)'}\n"
                     f"Consentimento LGPD aceito no formulário de {origin} em {stamp()}.")
            row = store.validate_profile({'name': texto['nome'], 'contact': texto['telefone'], 'email': texto['email'],
                                          'source': 'Site (formulário)', 'origin': 'Inbound', 'tags': 'site',
                                          'notes': notas})
            db.execute('BEGIN IMMEDIATE')
            try:
                manager = db.execute("SELECT id,name FROM team_users WHERE role='manager' AND active=1 ORDER BY id LIMIT 1").fetchone()
                if store.duplicate(row):
                    resultado, lid = 'duplicado', None
                else:
                    lid = store.insert_profile({**row, 'owner': manager['name'] if manager else row['owner']})
                    if manager:
                        db.execute('INSERT INTO team_assignments VALUES (?,?)', (lid, manager['id']))
                    resultado = 'ok'
                db.commit()
            except BaseException:
                db.rollback()
                raise
        with db:
            db.execute('INSERT INTO gf_agent_audit(agent,action,lead_id,detail,result,created) VALUES (?,?,?,?,?,?)',
                       ('site', 'captura', lid, json.dumps({'origem': origin}), resultado, stamp()))
    finally:
        db.close()


def install(app, path_getter):
    @app.options('/captura')
    async def preflight(request: Request):
        origin = request.headers.get('origin', '')
        if origin not in origens():
            return Response(status_code=403)
        response = cors(Response(status_code=204), origin)
        response.headers['Access-Control-Allow-Methods'] = 'POST'
        response.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        response.headers['Access-Control-Max-Age'] = '600'
        return response

    @app.post('/captura')
    async def capturar(request: Request):
        allowed = origens()
        if not allowed:
            return JSONResponse({'error': 'Não encontrado.'}, 404)
        origin = request.headers.get('origin', '')
        if origin not in allowed:
            security_event('captura_origem', 'denied', request)
            return JSONResponse({'error': 'Origem não permitida.'}, 403)
        if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'application/json':
            return cors(JSONResponse({'error': 'Envie JSON.'}, 415), origin)
        body = b''
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BYTES:
                return cors(JSONResponse({'error': 'Envio muito grande.'}, 413), origin)
        path = path_getter()
        # shortcut: atrás do proxy todo IP vira 127.0.0.1; ler X-Forwarded-For do proxy confiável na tarefa 18 (VPS).
        blocked = (limited(request, 'captura', client_key(request, path), LIMITE_IP, 3600)
                   or limited(request, 'captura-dia', (str(path), 'todos'), LIMITE_DIA, 86400))
        if blocked:
            return cors(blocked, origin)
        try:
            texto = validar(json.loads(body or b'null'))
            await run_in_threadpool(salvar, path, texto, origin)
        except json.JSONDecodeError:
            return cors(JSONResponse({'error': 'JSON inválido.'}, 422), origin)
        except ValueError as exc:
            return cors(JSONResponse({'error': str(exc)}, 422), origin)
        return cors(JSONResponse(RESPOSTA), origin)
