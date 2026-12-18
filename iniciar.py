"""Inicia a interface compilada e a API, só em localhost.

`--publica` inicia no lugar a entrada pública de voz (porta 8781, atrás de proxy HTTPS; nunca
expõe o painel). A telefonia continua desativada pelo controle do banco.
"""
import argparse
import os
import socket
import threading
import webbrowser
from pathlib import Path

import uvicorn


# Teto de conexões simultâneas: acima disso responde 503 na hora em vez de enfileirar (sobrecarga).
# IP do visitante: só o proxy local (Caddy) pode informá-lo por X-Forwarded-For; ignora FORWARDED_ALLOW_IPS do ambiente.
SERVIDOR = dict(host='127.0.0.1', log_level='info', server_header=False, limit_concurrency=100,
                proxy_headers=True, forwarded_allow_ips='127.0.0.1')


def local():
    from backend.security import PORT, load_mfa_key, load_voice_key
    load_mfa_key()
    load_voice_key()
    if not (Path(__file__).parent / 'frontend/dist/index.html').exists():
        raise SystemExit('Interface compilada ausente. Em frontend/, execute: npm run build')
    with socket.socket() as probe:
        if probe.connect_ex(('127.0.0.1', PORT)) == 0:
            raise SystemExit(f'Porta {PORT} em uso. Feche a outra instancia ou abra http://127.0.0.1:{PORT}')

    def open_when_ready():
        for _ in range(60):
            with socket.socket() as check:
                if check.connect_ex(('127.0.0.1', PORT)) == 0:
                    webbrowser.open(f'http://127.0.0.1:{PORT}')
                    return
            threading.Event().wait(.5)
    threading.Thread(target=open_when_ready, daemon=True).start()
    uvicorn.run('backend.main:app', port=PORT, **SERVIDOR)


def publica():
    from backend.security import load_voice_key
    load_voice_key()  # mesma chave local (private/openai.key) do painel, sem repetir o segredo em outro arquivo
    from backend.voice.public import database_path
    if not os.getenv('GF_SDR_DATA_DIR') or not database_path().is_file():
        raise SystemExit('Defina GF_SDR_DATA_DIR com a pasta de dados existente e inicie a plataforma primeiro.')
    uvicorn.run('backend.voice.public:app', host='127.0.0.1', port=8781,
                proxy_headers=False, access_log=False, ws_max_size=32768,
                ws_max_queue=16, limit_concurrency=30, server_header=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--publica', action='store_true', help='entrada pública de voz (8781)')
    (publica if parser.parse_args().publica else local)()
