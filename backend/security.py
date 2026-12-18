"""Local HTTP security controls. No credentials or request bodies are logged."""
import base64
from collections import deque
from datetime import datetime, timezone
import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import secrets
import threading
import time
from urllib.parse import urlsplit

from fastapi.responses import JSONResponse

def public_origin(value):
    """GF_PUBLIC_ORIGIN: endereço HTTPS do painel atrás do proxy (https://dominio[:porta], sem caminho).
    Vazio = só uso local. Qualquer outra forma é recusada para não abrir origem sem querer."""
    value = (value or "").strip()
    if not value:
        return ""
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment
            or parsed.hostname in {"localhost", "127.0.0.1", "::1"}):
        raise ValueError("GF_PUBLIC_ORIGIN inválido: use https://dominio, sem caminho nem usuário.")
    return "https://" + parsed.netloc


def port(value):
    """GF_SDR_PORT: porta local do painel. Cada instância de cliente usa a sua (padrão 8780)."""
    if not value:
        return 8780
    if not value.isdigit() or not 1024 <= int(value) <= 65535:
        raise ValueError("GF_SDR_PORT inválida: use um número entre 1024 e 65535.")
    return int(value)


PORT = port(os.getenv("GF_SDR_PORT", ""))
PUBLIC_ORIGIN = public_origin(os.getenv("GF_PUBLIC_ORIGIN", ""))
LOCAL_ORIGINS = frozenset({f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}",
                           "http://127.0.0.1:5173", "http://localhost:5173"} | ({PUBLIC_ORIGIN} if PUBLIC_ORIGIN else set()))
MAX_JSON_BYTES = 1_200_000
# GF_PRIVATE_DIR: chaves da instância (db.key, mfa.key). Cada cliente tem a sua; padrão: private/ do código.
PRIVATE_DIR = Path(os.getenv("GF_PRIVATE_DIR") or Path(__file__).resolve().parent.parent / "private")
SECURITY_LOG = logging.getLogger("grupo_franca.security")
class PrivateRotatingFileHandler(RotatingFileHandler):
    def doRollover(self):
        old = os.umask(0o077)
        try:
            super().doRollover()
            for index in range(1,self.backupCount+1):
                rotated = Path(f'{self.baseFilename}.{index}')
                if rotated.exists(): rotated.chmod(0o600)
        finally:
            os.umask(old)

if not SECURITY_LOG.handlers:
    # GF_SECURITY_LOG lets automated tests write elsewhere so synthetic events do
    # not bury the operator's real audit trail in diagnostics/security.log.
    override = os.getenv('GF_SECURITY_LOG')
    log_path = Path(override) if override else (
        Path(__file__).resolve().parent.parent / 'diagnostics' / 'security.log')
    log_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    prior_umask = os.umask(0o077)
    try:
        handler = PrivateRotatingFileHandler(log_path, maxBytes=2_000_000,
                                             backupCount=4, encoding='utf-8')
    finally:
        os.umask(prior_umask)
    log_path.chmod(0o600)
    handler.setFormatter(logging.Formatter('%(message)s'))
    SECURITY_LOG.addHandler(handler)
    SECURITY_LOG.setLevel(logging.INFO)
    SECURITY_LOG.propagate = False


class RateLimiter:
    """Small process-local ceiling; account lockout remains durable in SQLite."""
    def __init__(self):
        self.lock = threading.Lock()
        self.buckets = {}

    def check(self, key, limit, window):
        now = time.monotonic()
        with self.lock:
            if len(self.buckets) > 10000:
                self.buckets = {k: v for k, v in self.buckets.items() if v and v[-1] > now - 3600}
            bucket = self.buckets.setdefault(key, deque())
            while bucket and bucket[0] <= now - window:
                bucket.popleft()
            if len(bucket) >= limit:
                return max(1, int(window - (now - bucket[0]) + .999))
            bucket.append(now)
        return 0


limiter = RateLimiter()


def origin_allowed(value):
    if not value:
        return True
    try:
        parsed = urlsplit(value)
        return f"{parsed.scheme}://{parsed.netloc}" in LOCAL_ORIGINS and not parsed.username
    except ValueError:
        return False


def event(action, outcome, request, user_id=None):
    # IP and User-Agent are deliberately not stored; a short digest links bursts.
    remote = request.client.host if request.client else "unknown"
    SECURITY_LOG.info("security %s", json.dumps({
        "at": datetime.now(timezone.utc).isoformat(),
        "request_id": getattr(request.state, "request_id", ""),
        "action": action, "outcome": outcome, "user_id": user_id,
        "ip_hash": hashlib.sha256(remote.encode()).hexdigest()[:12],
    }, separators=(",", ":")))


_ALERTS = {}


def recent_alerts(path=None, hours=24, now=None):
    """Falhas de acesso recentes para o aviso do gerente; None quando não houve nenhuma."""
    path = Path(path or SECURITY_LOG.handlers[0].baseFilename)
    since = (now or datetime.now(timezone.utc)).timestamp() - hours * 3600
    counts, last = {}, None
    try:
        # O painel do gerente pede isto a cada atualização: sem mudança no log (nem no minuto), reaproveita.
        info = path.stat()
        key = (str(path), info.st_mtime_ns, info.st_size, hours, int(since // 60))
        if key in _ALERTS:
            return _ALERTS[key]
        # shortcut: lê só o arquivo atual (2 MB); se o log girar no meio do dia, perde a parte antiga.
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            item = json.loads(line.removeprefix("security "))
            if item["outcome"] not in ("denied", "blocked") or datetime.fromisoformat(item["at"]).timestamp() < since:
                continue
        except (ValueError, KeyError, TypeError):
            continue
        action = "mfa" if item["action"].startswith("mfa") else item["action"]
        counts[action] = counts.get(action, 0) + 1
        last = max(last or item["at"], item["at"])
    result = {"hours": hours, "counts": counts, "total": sum(counts.values()), "last": last} if counts else None
    _ALERTS.clear()
    _ALERTS[key] = result
    return result


def due_alert(path, state, now=None, limit=10, hours=1, cooldown_hours=6):
    """Resumo para o e-mail de alerta, só se passou do limite e o último aviso já tem mais de `cooldown_hours`."""
    now = now or datetime.now(timezone.utc)
    alerts = recent_alerts(path, hours, now)
    if not alerts or alerts["total"] < limit:
        return None
    try:
        if now.timestamp() - float(Path(state).read_text()) < cooldown_hours * 3600:
            return None
    except (OSError, ValueError):
        pass
    return alerts


def apply_headers(request, response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "microphone=(self), camera=(), geolocation=(), payment=()"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data: blob:; font-src 'self' data:; "
        f"connect-src 'self' ws://127.0.0.1:{PORT} ws://localhost:{PORT}"
        + (" wss://" + urlsplit(PUBLIC_ORIGIN).netloc if PUBLIC_ORIGIN else "") + "; "
        "media-src 'self' blob:; worker-src 'self' blob:; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
    response.headers["X-Request-ID"] = request.state.request_id
    response.headers["X-Permitted-Cross-Domain-Policies"] = "none"
    if request.url.scheme == "https" and request.url.hostname not in {"127.0.0.1", "localhost"}:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/api/") or request.url.path == "/oauth/google/callback":
        response.headers["Cache-Control"] = "no-store"
    return response


def limited(request, scope, identity, limit, window):
    retry = limiter.check((scope, identity), limit, window)
    if not retry:
        return None
    event("rate_limit", "blocked", request)
    return JSONResponse({"error": "Muitas solicitações. Aguarde e tente novamente."}, 429,
                        headers={"Retry-After": str(retry)})


def client_key(request, database):
    remote = request.client.host if request.client else "unknown"
    return (str(database), remote)


def session_key(request, database):
    cookie = request.cookies.get("gf_session", "")
    return (str(database), hashlib.sha256(cookie.encode()).hexdigest())


def new_request_id():
    return secrets.token_hex(8)


def _private_file(path):
    """Read a secret file only if it is a regular file readable by its owner alone."""
    if not path.exists():
        return None
    if path.is_symlink() or path.stat().st_mode & 0o077:
        raise RuntimeError(f"Permissões inseguras de {path.name}.")
    return path.read_text(encoding="ascii").strip()


def load_mfa_key(key_file=None):
    """The process environment wins; private/mfa.key is the Linux restart fallback."""
    if os.getenv("GF_SECURITY_MFA_KEY"):
        return
    encoded = _private_file(Path(key_file) if key_file else PRIVATE_DIR / "mfa.key")
    if encoded is None:
        return
    try:
        raw = base64.b64decode(encoded, altchars=b"-_", validate=True)
    except ValueError:
        raw = b""
    if len(raw) != 32:
        raise RuntimeError("Formato inválido da chave MFA local.")
    os.environ["GF_SECURITY_MFA_KEY"] = encoded


def valid_voice_key(value):
    return value.startswith("sk-") and 20 <= len(value) <= 500 and not any(c.isspace() for c in value)


def load_voice_key(key_file=None):
    """The process environment wins; private/openai.key is the Linux restart fallback."""
    if os.getenv("GF_VOICE_OPENAI_API_KEY"):
        return
    value = _private_file(Path(key_file) if key_file else PRIVATE_DIR / "openai.key")
    if value is None:
        return
    if not valid_voice_key(value):
        raise RuntimeError("Formato inválido da chave de voz local.")
    os.environ["GF_VOICE_OPENAI_API_KEY"] = value
