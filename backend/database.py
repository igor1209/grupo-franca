"""Banco do CRM cifrado em repouso: SQLCipher 4 (AES-256, HMAC por página). Todo acesso passa por aqui.

A chave fica em GF_DB_KEY_FILE (padrão private/db.key, 64 hex). Sem esse arquivo o banco abre sem cifra
(testes e instalações ainda não migradas); `python ferramentas.py cifrar-banco` migra e cria a chave.
Importe `sqlite3` deste módulo: as exceções e o Row do SQLCipher são classes diferentes das do stdlib.
"""
import os
import re
import secrets
from datetime import datetime
from pathlib import Path

from sqlcipher3 import dbapi2 as sqlite3

__all__ = ('sqlite3', 'connect', 'key', 'key_file', 'encrypt_file', 'export_plain')


# Os testes trocam este padrão: um teste que limpa o ambiente não pode cair na chave real.
DEFAULT_KEY_FILE = Path(__file__).resolve().parent.parent / 'private' / 'db.key'


def key_file():
    if os.getenv('GF_DB_KEY_FILE'):
        return Path(os.environ['GF_DB_KEY_FILE'])
    # Instância de cliente: a chave do banco fica na pasta privada dela (GF_PRIVATE_DIR).
    return Path(os.environ['GF_PRIVATE_DIR']) / 'db.key' if os.getenv('GF_PRIVATE_DIR') else DEFAULT_KEY_FILE


def key():
    try:
        raw = key_file().read_text().strip()
    except FileNotFoundError:
        return None
    if not re.fullmatch(r'[0-9a-f]{64}', raw):
        raise RuntimeError(f'Chave do banco inválida em {key_file()}')
    return raw


def connect(path, **kwargs):
    db = sqlite3.connect(path, **kwargs)
    secret = key()
    if secret:
        db.execute(f"PRAGMA key = \"x'{secret}'\"")  # precisa ser o primeiro comando da conexão
        try:
            db.execute('SELECT count(*) FROM sqlite_master').fetchone()  # chave errada falha aqui, não no meio de um script
        except sqlite3.DatabaseError:
            db.close()
            raise
    return db


def _tables(db, schema='main'):
    names = [r[0] for r in db.execute(f"SELECT name FROM {schema}.sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]  # noqa: S608
    return {n: db.execute(f'SELECT count(*) FROM {schema}."{n}"').fetchone()[0] for n in names}  # noqa: S608


def _export(db, target, target_key):
    """Copia o banco aberto em `db` para `target` (cifrado com target_key, ou sem cifra com '')."""
    version = db.execute('PRAGMA user_version').fetchone()[0]
    db.execute(f"ATTACH DATABASE ? AS destino KEY \"{target_key}\"", (str(target),))
    try:
        db.execute("SELECT sqlcipher_export('destino')")
        db.execute(f'PRAGMA destino.user_version = {int(version)}')
        if _tables(db, 'destino') != _tables(db):
            raise RuntimeError('Cópia incompleta: contagem de linhas diferente.')
        if db.execute('PRAGMA destino.integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('Cópia corrompida.')
    finally:
        db.execute('DETACH DATABASE destino')


def encrypt_file(path):
    """Cifra no lugar um banco sem cifra e cria a chave. O original vai para backups/ e só sai por decisão do dono."""
    path, keypath = Path(path), key_file()
    if keypath.exists():
        raise RuntimeError(f'Já existe chave em {keypath}: o banco já foi cifrado.')
    if any(path.with_name(path.name + suffix).exists() for suffix in ('-wal', '-journal')):
        raise RuntimeError('Banco em uso (journal/WAL presente). Pare o servidor antes.')
    secret, temp = secrets.token_hex(32), path.with_name(path.name + '.cifrando')
    temp.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    try:
        _export(db, temp, f"x'{secret}'")
    finally:
        db.close()
    keypath.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(keypath, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w') as handle:
        handle.write(secret)
        handle.flush()
        os.fsync(handle.fileno())
    aside = path.parent / 'backups' / ('sdr-sem-cifra-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '.sqlite3')
    aside.parent.mkdir(mode=0o700, exist_ok=True)
    os.replace(path, aside)
    os.replace(temp, path)
    os.chmod(path, 0o600)
    return aside


def export_plain(path, target):
    """Cópia consistente e SEM cifra (para backup.sh cifrar com gpg). Grave só em pasta privada."""
    db = connect(path)
    try:
        _export(db, target, '')
    finally:
        db.close()
    os.chmod(target, 0o600)
