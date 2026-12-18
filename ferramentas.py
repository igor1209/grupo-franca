"""Ferramentas locais do projeto (Linux). Uso: python ferramentas.py <comando> [opções]

  chave        salva a chave OpenAI da voz em private/openai.key (entrada oculta)
  config       mostra só a PRESENÇA das variáveis de voz do servidor (--pid, --current)
  diagnostico  diagnóstico somente leitura; --online consulta serviços externos sem criar chamadas
  banco        verifica a consistência do banco sem alterar dados
  cifrar-banco cifra o banco (SQLCipher) e cria private/db.key; servidor parado
  alerta-painel   e-mail quando o painel cai e quando volta (agendado a cada 5 min)
  exportar-banco  cópia SEM cifra do banco, para o backup.sh cifrar com gpg
  microfone    sonda local de microfone em http://127.0.0.1:8791 (não grava áudio)
  ligar-teste  liga para o SEU número (lista de teste) pelo tronco SIP, com trava e teto de tempo
  nova-instancia  CRM de um cliente com pasta, chaves e porta próprias
  checar-instancia  segurança do CRM de um cliente antes do primeiro dado
  testes       testes do backend com conexões externas proibidas

Os módulos de `backend` são importados dentro de cada comando: `testes` precisa definir as
variáveis de log antes de qualquer importação.
"""
import argparse
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import socket
from backend.database import sqlite3, connect
import subprocess
import sys
import time
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
PORTA = int(os.getenv("GF_SDR_PORT") or 8780)  # porta da instância (cada cliente tem a sua)


# --- chave -----------------------------------------------------------------------------------
def chave(args):
    import getpass
    from backend.security import PRIVATE_DIR, load_voice_key, valid_voice_key
    if not sys.stdin.isatty():
        raise SystemExit("Abra um terminal interativo local.")
    value = getpass.getpass("Cole a chave OpenAI (entrada oculta): ").strip()
    if not valid_voice_key(value):
        raise SystemExit("Chave inválida ou vazia; nada foi salvo.")
    PRIVATE_DIR.mkdir(mode=0o700, exist_ok=True)
    PRIVATE_DIR.chmod(0o700)
    target = PRIVATE_DIR / "openai.key"
    if target.is_symlink():
        raise SystemExit("Arquivo de chave inseguro; nada foi salvo.")
    temporary = PRIVATE_DIR / (".openai.key." + str(os.getpid()))
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            stream.write(value + "\n")
        temporary.replace(target)
        target.chmod(0o600)
    finally:
        temporary.unlink(missing_ok=True)
    # Verify permissions and format without showing the value.
    original = os.environ.pop("GF_VOICE_OPENAI_API_KEY", None)
    try:
        load_voice_key(target)
        print("Chave de voz local: configurada. Reinicie o servidor.")
    finally:
        os.environ.pop("GF_VOICE_OPENAI_API_KEY", None)
        if original is not None:
            os.environ["GF_VOICE_OPENAI_API_KEY"] = original


# --- config ----------------------------------------------------------------------------------
def process_environment(pid):
    raw = (Path("/proc") / str(pid) / "environ").read_bytes()
    return {name.decode("ascii", "ignore"): value.decode("utf-8", "ignore")
            for field in raw.split(b"\0") if b"=" in field
            for name, value in [field.split(b"=", 1)]}


def server_pid(port=PORTA):
    try:
        result = subprocess.run(["ss", "-ltnp", f"sport = :{port}"],  # noqa: S603, S607
                                capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit("Não foi possível consultar a porta local do servidor.") from None
    match = re.search(r"\bpid=(\d+)\b", result.stdout)
    if not match:
        raise SystemExit(f"Nenhum processo acessível escuta na porta {port}. Inicie o servidor local primeiro.")
    return int(match.group(1))


def config(args):
    from backend.voice.config import configuration_status
    try:
        env = os.environ if args.current else process_environment(args.pid if args.pid is not None else server_pid())
    except FileNotFoundError:
        raise SystemExit("O PID informado não está em execução. Execute sem --pid para localizar a porta 8780.") from None
    except (PermissionError, ValueError, OSError):
        raise SystemExit("Não foi possível ler o ambiente do servidor local.") from None
    for name, status in configuration_status(env).items():
        print(f"{name}: {status}")


# --- diagnostico -----------------------------------------------------------------------------
def diagnose(env, online=False):
    from backend.voice.config import config_errors, settings
    from backend.voice.policy import Policy
    result = {"mode": "read_only", "calls_created": 0, "messages_sent": 0, "events_created": 0,
              "configuration_errors": config_errors(env), "online_requested": online,
              "voice_calendar_actions": "disabled", "voice_callbacks": "disabled"}
    db = Path(env.get("GF_SDR_DATA_DIR", "")) / "sdr.sqlite3"
    result["database_exists"] = bool(env.get("GF_SDR_DATA_DIR") and db.is_file())
    result["frontend_built"] = (ROOT / "frontend/dist/index.html").is_file()
    if result["database_exists"]:
        try:
            with connect(db.resolve().as_uri() + "?mode=ro", uri=True) as connection:
                result["database_check"] = connection.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                result["voice_migration_present"] = bool(connection.execute("SELECT 1 FROM sqlite_master WHERE name='voice_migrations'").fetchone())
        except sqlite3.Error:
            result["database_check"] = False
    if not online:
        result["connectivity"] = "not_checked_use_online_explicitly"
        return result
    if result["configuration_errors"]:
        result["connectivity"] = "blocked_incomplete_configuration"
        return result
    from backend.voice.providers import TwilioPhone, check_realtime_capacity
    from backend.voice.config import AgentVersion
    try:
        client = TwilioPhone(env).client
        account = client.api.accounts(env["GF_VOICE_TWILIO_ACCOUNT_SID"]).fetch()
        result["twilio_account_active"] = account.status == "active"
        numbers = client.incoming_phone_numbers.list(phone_number=env["GF_VOICE_FROM"], limit=1)
        verified = numbers or client.outgoing_caller_ids.list(phone_number=env["GF_VOICE_FROM"], limit=1)
        result["twilio_origin_found"] = bool(verified)
    except Exception:
        result["twilio"] = "authentication_or_network_check_failed"
    try:
        cfg = settings(env)
        check_realtime_capacity({**cfg, "policy": json.dumps(Policy().model_dump())}, AgentVersion().model_dump(), env)
        result["realtime_session"] = "acknowledged_no_response_requested"
    except Exception:
        result["realtime_session"] = "authentication_model_or_network_check_failed"
    try:
        with urlopen(settings(env)["public_url"] + "/twilio/status/diagnostico", timeout=8) as response:  # noqa: S310
            result["public_https_status"] = response.status
    except HTTPError as error:
        result["public_https_status"] = error.code
    except Exception:
        result["public_https_status"] = "tls_dns_or_network_check_failed"
    result["limitations"] = "GET HTTPS não valida assinatura, handshake WSS, áudio, cobertura, custo ou chamada real. 405 sugere rota POST disponível, não prova integração completa."
    return result


def diagnostico(args):
    try:
        report = diagnose(dict(os.environ), args.online)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        failed = report["configuration_errors"] or not report["database_exists"] or report.get("database_check") is not True or not report["frontend_built"]
        if args.online:
            failed = failed or report.get("twilio_account_active") is not True or report.get("twilio_origin_found") is not True or report.get("realtime_session") != "acknowledged_no_response_requested" or report.get("public_https_status") != 405
        raise SystemExit(1 if failed else 0)
    except (ValueError, OSError):
        print("Diagnóstico não concluído. Confira a configuração local; detalhes sensíveis não serão exibidos.")
        raise SystemExit(1)


# --- banco -----------------------------------------------------------------------------------
STAGES = {"new", "contacted", "qualified", "meeting", "proposal", "won", "lost"}


def verify(path):
    from backend.team import PERMISSIONS
    checks = []

    def add(name, ok, detail="", warning=False):
        checks.append({"check": name, "status": "ok" if ok else ("warning" if warning else "failed"), "detail": detail})
    if not path.is_file():
        add("Banco existente", False, "Inicie a plataforma com a pasta de dados correta antes de verificar.")
        return checks
    db = connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        expected = {"team_users", "team_assignments", "team_stages", "leads", "meetings", "gf_calendar", "wa_connections"}
        missing = expected - tables
        add("Estrutura da plataforma", not missing, "Tabelas ausentes: " + ", ".join(sorted(missing)) if missing else "")
        if missing:
            return checks
        add("Integridade SQLite", all(r[0] == "ok" for r in db.execute("PRAGMA quick_check")))
        add("Referências entre registros", not db.execute("PRAGMA foreign_key_check").fetchone())
        managers = db.execute("SELECT count(*) FROM team_users WHERE role='manager' AND active=1").fetchone()[0]
        add("Gerente ativo", managers == 1, "Quantidade: " + str(managers))
        sellers = db.execute("SELECT count(*) FROM team_users WHERE role='seller' AND active=1").fetchone()[0]
        add("Vendedores ativos", sellers > 0, "Quantidade: " + str(sellers), warning=True)
        unassigned = db.execute("SELECT count(*) FROM leads l LEFT JOIN team_assignments a ON a.lead_id=l.id WHERE a.lead_id IS NULL").fetchone()[0]
        add("Carteiras atribuídas", unassigned == 0, "Contatos sem responsável: " + str(unassigned))
        inactive = db.execute("SELECT count(*) FROM team_assignments a JOIN team_users u ON u.id=a.user_id WHERE u.active=0").fetchone()[0]
        add("Carteiras de usuários ativos", inactive == 0, "Contatos com responsável inativo: " + str(inactive), warning=True)
        invalid = 0
        for row in db.execute("SELECT permissions FROM team_users"):
            try:
                value = json.loads(row[0])
                if not isinstance(value, list) or any(p not in PERMISSIONS for p in value):
                    invalid += 1
            except (ValueError, TypeError):
                invalid += 1
        add("Permissões reconhecidas", invalid == 0, "Registros inválidos: " + str(invalid))
        invalid_stages = sum(1 for row in db.execute("SELECT stage FROM team_stages") if row[0] not in STAGES)
        add("Etapas comerciais reconhecidas", invalid_stages == 0)
        conflicts = db.execute("""SELECT count(*) FROM meetings a JOIN meetings b ON a.id<b.id
            AND a.active=1 AND b.active=1 AND a.start<b.end AND a.end>b.start""").fetchone()[0]
        add("Reservas sem sobreposição", conflicts == 0, "Conflitos locais: " + str(conflicts))
        return checks
    finally:
        db.close()


def banco(args):
    try:
        checks = verify(args.banco)
    except (sqlite3.Error, OSError):
        print("Não foi possível verificar o banco. Confira o acesso e tente com a plataforma fechada.")
        raise SystemExit(1)
    for item in checks:
        label = {"ok": "OK", "warning": "ATENÇÃO", "failed": "FALHA"}[item["status"]]
        print(f"[{label}] {item['check']}" + (f" — {item['detail']}" if item["detail"] else ""))
    print("\nVerificação interna concluída. O teste não acessa WhatsApp ou Google e não substitui o teste de login de vendedor.")
    raise SystemExit(int(any(item["status"] == "failed" for item in checks)))


# --- microfone -------------------------------------------------------------------------------
class ProbeHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        files = {"/": ROOT / "diagnostics" / "audio_probe.html",
                 "/voice-capture.js": ROOT / "diagnostics" / "voice-capture.js"}
        path = files.get(self.path)
        if not path or not path.is_file():
            self.send_error(404)
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8" if self.path == "/" else "text/javascript; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        if self.path != "/report" or self.headers.get("Content-Type") != "application/json":
            self.send_error(404)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 2048:
                raise ValueError()
            report = json.loads(self.rfile.read(size))
            result = {key: report.get(key) for key in ("secure", "mediaDevices", "trackBefore", "trackDuring",
                "trackAfter", "contextState", "contextAfter", "contextSampleRate", "sameContext",
                "maximumRms", "maximumPcmRms", "pcmChunks", "error")}
            (ROOT / "diagnostics" / "microfone_resultado.json").write_text(json.dumps(result, ensure_ascii=False))
        except (ValueError, TypeError, KeyError):
            self.send_error(400)
            return
        self.send_response(204)
        self.end_headers()

    def log_message(self, format, *args):
        pass


def microfone(args):
    print("Diagnóstico local em http://127.0.0.1:8791", flush=True)
    HTTPServer(("127.0.0.1", 8791), ProbeHandler).serve_forever()


def cifrar_banco(args):
    from backend.database import encrypt_file, key_file
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", PORTA)) == 0:
            raise SystemExit(f"Servidor rodando na porta {PORTA}. Pare o serviço antes de cifrar o banco.")
    original = encrypt_file(args.banco)
    print(f"Banco cifrado: {args.banco}\nChave: {key_file()} (copie para fora desta máquina)\n"
          f"Cópia SEM cifra guardada em {original}: apague depois de conferir o sistema.")


def girar_chave_mfa(args):
    """Troca private/mfa.key sem recadastro: recifra os segredos e só descarta a chave antiga depois de conferir."""
    import base64, secrets as rnd
    from backend import mfa
    from backend.security import PRIVATE_DIR, load_mfa_key
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", PORTA)) == 0:
            raise SystemExit(f"Servidor rodando na porta {PORTA}. Pare o serviço antes de trocar a chave do MFA.")
    os.environ.pop("GF_SECURITY_MFA_KEY", None)
    load_mfa_key()
    old = mfa.key()
    if old is None:
        raise SystemExit("Sem private/mfa.key: nada a trocar.")
    atual, nova, anterior = PRIVATE_DIR / "mfa.key", PRIVATE_DIR / "mfa.key.nova", PRIVATE_DIR / "mfa.key.anterior"
    new = rnd.token_bytes(32)
    fd = os.open(nova, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(base64.urlsafe_b64encode(new).decode())
        handle.flush(); os.fsync(handle.fileno())
    db = connect(args.banco)
    try:
        total = mfa.rotate(db, old, new)
        # Se cair aqui, o banco já usa a chave nova: renomeie mfa.key.nova para mfa.key.
        os.replace(atual, anterior)
        os.replace(nova, atual)
        os.environ["GF_SECURITY_MFA_KEY"] = base64.urlsafe_b64encode(new).decode()
        for uid, blob in db.execute("SELECT user_id,secret FROM team_mfa"):
            mfa.open_secret(uid, blob)
    finally:
        db.close()
    anterior.unlink()
    print(f"Chave do MFA trocada: {total} autenticador(es) recifrado(s); ninguém precisa recadastrar.")


ALERT_STATE = Path(os.getenv("GF_SDR_DATA_DIR") or Path.home() / "GrupoFrancaSDR") / "alerta-seguranca.ultimo"
ALERT_LABELS = {"login": "senhas erradas", "mfa": "códigos do autenticador errados",
                "rate_limit": "bloqueios por excesso de pedidos", "origin": "pedidos de origem estranha"}


def send_alert(subject, body):
    """Envia um e-mail ao dono. SMTP e destino vêm de private/alerta.env."""
    from email.message import EmailMessage
    from backend.connectors import Credentials, Mail, email_address
    message = EmailMessage()
    message["From"] = email_address(os.getenv("GF_MAIL_FROM", ""))
    message["To"] = email_address(os.getenv("GF_ALERT_EMAIL"))
    message["Subject"] = f"[Grupo França] {subject}"
    message.set_content(body)
    try:
        connection = Mail(Credentials()).smtp()
    except ValueError as exc:
        raise SystemExit(str(exc))
    try:
        connection.send_message(message)
    finally:
        connection.close()
    print("Alerta enviado.")


def need_alert_email():
    if not os.getenv("GF_ALERT_EMAIL"):
        raise SystemExit("Defina GF_ALERT_EMAIL (e o SMTP) em private/alerta.env.")


def alerta_seguranca(args):
    """E-mail ao dono quando há muitas falhas de acesso (no máximo um a cada 6 h)."""
    from backend import security
    need_alert_email()
    alerts = {"hours": 1, "total": 0, "counts": {}, "last": "-"} if args.teste else security.due_alert(None, ALERT_STATE)
    if not alerts:
        return
    detalhes = "\n".join(f"- {n} {ALERT_LABELS.get(acao, acao)}" for acao, n in sorted(alerts["counts"].items()))
    send_alert("teste do alerta de segurança" if args.teste else f"{alerts['total']} falhas de acesso na última hora",
               ("Teste: o alerta de segurança está funcionando." if args.teste else
                f"O painel registrou {alerts['total']} falhas de acesso na última hora:\n{detalhes}\n"
                f"Última: {alerts['last']}.\n\nSe não foi você, troque a senha e confira \"Sessões ativas\" no painel.")
               + "\n\nPróximo aviso só depois de 6 horas.")
    if not args.teste:
        ALERT_STATE.write_text(str(time.time()))


PANEL_STATE = ALERT_STATE.with_name("painel-fora.desde")


def panel_status(url):
    """Código HTTP de /healthz, ou None se nem respondeu."""
    try:
        with urlopen(f"{url.rstrip('/')}/healthz", timeout=10) as response:  # noqa: S310
            return response.status
    except HTTPError as exc:
        return exc.code
    except OSError:
        return None


def alerta_painel(args):
    """E-mail quando o painel cai e quando volta; um por queda (o estado fica em PANEL_STATE)."""
    need_alert_email()
    status = panel_status(args.url)
    if status == 200:
        if PANEL_STATE.exists():
            send_alert("painel voltou", f"O painel voltou a responder. Estava fora desde {PANEL_STATE.read_text()}.")
            PANEL_STATE.unlink()
    elif not PANEL_STATE.exists():
        desde = time.strftime("%d/%m/%Y %H:%M")
        send_alert("painel fora do ar", f"O painel não respondeu ({status or 'sem resposta'}) às {desde}.\n"
                   "Veja no computador: systemctl --user status grupofranca-local\n\nAviso de volta quando ele responder.")
        PANEL_STATE.write_text(desde)


def reter_dados(args):
    """LGPD: lista (ou, com --apagar, exclui) contatos parados há mais de --meses. Sem volta: rode antes sem --apagar."""
    from backend.team import TeamStore
    store = TeamStore(args.banco)
    try:
        ids = store.purge_stale(args.meses, apply=args.apagar)
    finally:
        store.db.close()
    print(f"{len(ids)} contato(s) sem atividade há mais de {args.meses} meses"
          + (": apagados." if args.apagar else f" (nada apagado; use --apagar): {ids}"))


def exportar_banco(args):
    from backend.database import export_plain
    export_plain(args.banco, args.destino)


# --- testes ----------------------------------------------------------------------------------
def testes(args):
    # Keep synthetic test sessions out of the operator's real diagnostics logs.
    os.environ.setdefault("GF_VOICE_EVENT_LOG", os.path.join(tempfile.mkdtemp(prefix="gf_voice_test_"), "voice_events.log"))
    os.environ.setdefault("GF_SECURITY_LOG", os.path.join(tempfile.mkdtemp(prefix="gf_sec_test_"), "security.log"))
    # Test databases stay unencrypted unless a test sets its own key (the real private/db.key never applies).
    os.environ["GF_DB_KEY_FILE"] = os.path.join(tempfile.mkdtemp(prefix="gf_db_test_"), "sem-chave")
    import backend.database
    backend.database.DEFAULT_KEY_FILE = backend.database.Path(os.environ["GF_DB_KEY_FILE"])
    # MFA fail-closed só desligado neste processo de testes (ver backend/tests/conftest.py).
    import backend.mfa
    backend.mfa.REQUIRED = False

    def offline(event, hook_args):
        if event == "socket.connect":
            raise RuntimeError("Conexão externa proibida nos testes offline.")
    sys.addaudithook(offline)
    suite = unittest.defaultTestLoader.discover("backend/tests", pattern=args.padrao)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)


def agente_token(args):
    """Gera (ou substitui) o token de um agente. O token aparece UMA vez; o banco guarda só o hash."""
    from backend import agents
    from backend.team import TeamStore
    scopes = args.escopos.split(",") if args.escopos else list(agents.SCOPES)
    store = TeamStore(args.banco)
    try:
        if args.revogar:
            agents.revoke_key(store.db, args.nome)
            print(f"Token de '{args.nome}' revogado.")
            return
        token = agents.create_key(store.db, args.nome, scopes)
    finally:
        store.db.close()
    if args.arquivo:
        path = Path(args.arquivo)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(token + "\n")
        print(f"Agente: {args.nome}\nEscopos: {', '.join(scopes)}\nToken gravado em {path} (permissão 0600).")
        return
    print(f"Agente: {args.nome}\nEscopos: {', '.join(scopes)}\nToken (guarde agora, não será mostrado de novo):\n{token}")


SITES_ACEITOS = {"sem site", "site não localizado", "fora do ar", "site fraco"}


def lead_padrao(line, email=True):
    """Padrão do dono para subir ao CRM: com telefone, com e-mail e site ausente, fora do ar ou fraco. Devolve o que falta.
    email=False (--sem-email): liberado pelo dono em 12/12/2026 para lotes só com celular.
    Site fora do ar ou fraco: liberado pelo dono em 16/12/2026; site bom fica de fora."""
    values = {str(k).strip().lower(): str(v or "").strip() for k, v in line.items() if k}
    phone = values.get("contato") or values.get("telefone") or values.get("contact") or ""
    missing = []
    if not phone or "@" in phone:
        missing.append("sem telefone")
    if email and "@" not in values.get("email", values.get("e-mail", "")):
        missing.append("sem e-mail")
    if values.get("site", "").lower() not in SITES_ACEITOS:
        missing.append("site precisa ser: " + ", ".join(sorted(SITES_ACEITOS)))
    return missing


def importar_leads(args):
    """Envia um CSV ao painel com o token de um agente (cria só contatos novos)."""
    import csv
    import urllib.error
    import urllib.request

    from backend.commercial import ALIASES, norm

    url = os.getenv("GF_CRM_URL", f"http://127.0.0.1:{PORTA}").rstrip("/")
    if not url.startswith(("https://", "http://127.0.0.1:", "http://localhost:")):
        raise SystemExit("GF_CRM_URL precisa ser https ou local: o token não sai sem cifra.")
    token = args.token_arquivo.read_text(encoding="utf-8").strip()
    with args.csv.open(encoding="utf-8-sig", newline="") as fh:
        try:
            dialect = csv.Sniffer().sniff(fh.read(12000), delimiters=";,\t")
        except csv.Error:
            raise SystemExit("CSV sem separador reconhecível: use vírgula, ponto e vírgula ou tabulação, com cabeçalho.") from None
        fh.seek(0)
        reader = csv.DictReader(fh, dialect=dialect)
        mapping = {key: next((h for h in reader.fieldnames or [] if norm(h) in names), "") for key, names in ALIASES.items()}
        rows, numbers = [], []
        for number, line in enumerate(reader, 2):
            missing = lead_padrao(line, email=not args.sem_email)
            if missing:
                print(f"  linha {number} fora do padrão: {', '.join(missing)}")
                continue
            numbers.append(number)
            rows.append({key: line.get(h) or "" for key, h in mapping.items() if h})
    for start in range(0, len(rows), 50):
        request = urllib.request.Request(  # noqa: S310 - esquema conferido acima
            url + "/api/agent/v1/leads", data=json.dumps({"leads": rows[start:start + 50]}).encode(),
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
                result = json.load(response)
        except urllib.error.HTTPError as exc:
            raise SystemExit(f"Recusado ({exc.code}): {exc.read().decode(errors='replace')[:300]}") from None
        print(f"Criados: {result['created']}")
        for item in result["skipped"]:
            print(f"  linha {numbers[start + item['item'] - 1]}: {item['motivo']}")


def ligar_teste(args):
    """Uma ligação de TESTE pelo tronco SIP: a OpenAI disca para o seu número e a IA fala com você."""
    import asyncio
    env_file = Path(args.ambiente).expanduser()
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.partition("=")
            if sep and key.strip() and not key.lstrip().startswith("#"):
                os.environ[key.strip()] = value.strip()
    from backend.security import load_voice_key
    load_voice_key()
    from backend.voice import sip
    from backend.voice.config import OPENING, environment
    env = {**environment(), **{k: os.environ.get(k, "") for k in sip.NEEDED + ("GF_VOICE_TEST_PHONES",)}}
    instructions = ("Você é o assistente virtual do Grupo França numa ligação de TESTE com o dono da empresa. "
                    "Fale em português do Brasil, frases curtas e naturais, e deixe a pessoa interromper. "
                    "Abra com: " + OPENING.replace("[primeiro nome]", "você"))
    async def go():
        session = await sip.originate(args.numero, env, instructions)
        print("Ligação pedida. Atenda o celular. Eventos:")
        await sip.watch(session, env, args.segundos)
    try:
        asyncio.run(go())
    except sip.SipError as exc:
        raise SystemExit(str(exc))


# --- nova-instancia --------------------------------------------------------------------------
PORTAS_RESERVADAS = {5173, 8780, 8781, 8791}  # Vite, painel do dono, voz pública, sonda de microfone


def nova_instancia(args):
    """CRM de um cliente: pasta de dados, chaves e porta próprias. Nada é compartilhado com outra instância."""
    import base64
    import secrets
    slug, porta, raiz = args.cliente, args.porta, args.raiz.resolve()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,40}", slug):
        raise SystemExit("Nome inválido: use letras minúsculas, números e hífen (ex.: clinica-arrecife).")
    if not 1024 <= porta <= 65535 or porta in PORTAS_RESERVADAS:
        raise SystemExit(f"Porta {porta} não pode ser usada (reservadas: {sorted(PORTAS_RESERVADAS)}).")
    dominio = site = None
    if args.dominio:
        dominio = urlsplit("https://" + args.dominio)
        if (not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", args.dominio) or dominio.hostname in {"localhost"}):
            raise SystemExit("Domínio inválido: use só o nome, ex.: crm-clinica.seudominio.com.br")
    if args.site:
        site = urlsplit(args.site)
        if site.scheme != "https" or not site.hostname or site.path not in ("", "/") or site.query or site.username:
            raise SystemExit("Site inválido: use https://dominio-do-site-do-cliente, sem caminho.")
    base = raiz / slug
    if base.exists():
        raise SystemExit(f"A instância {slug} já existe. Nada foi alterado.")
    for env in raiz.glob("*/painel.env") if raiz.is_dir() else []:
        if f"GF_SDR_PORT={porta}\n" in env.read_text():
            raise SystemExit(f"Porta {porta} já usada por {env.parent.name}.")
    old = os.umask(0o077)
    try:
        raiz.mkdir(parents=True, exist_ok=True)
        base.mkdir(mode=0o700)
        for pasta in ("dados", "private"):
            (base / pasta).mkdir(mode=0o700)
        (base / "private/db.key").write_text(secrets.token_hex(32) + "\n")
        (base / "private/mfa.key").write_text(base64.b64encode(secrets.token_bytes(32), altchars=b"-_").decode() + "\n")
        env = (f"GF_SDR_PORT={porta}\nGF_SDR_DATA_DIR={base / 'dados'}\nGF_PRIVATE_DIR={base / 'private'}\n"
               f"GF_BACKUP_DIR={base / 'backups'}\n")
        if dominio:
            env += f"GF_PUBLIC_ORIGIN=https://{args.dominio}\n"
            (base / "Caddyfile").write_text(f"{args.dominio} {{\n\ttls {{\n\t\tprotocols tls1.3\n\t}}\n"
                                            f"\tencode zstd gzip\n\treverse_proxy 127.0.0.1:{porta}\n}}\n")
        if site:
            env += f"GF_CAPTURA_ORIGENS=https://{site.netloc}\n"
        (base / "painel.env").write_text(env)
    finally:
        os.umask(old)
    print(f"Instância {slug} criada em {base} (porta {porta}). Chaves em {base / 'private'} (0600), sem cópia na tela.")
    print(f"Iniciar: set -a; . {base / 'painel.env'}; set +a; .venv/bin/python iniciar.py")
    print("Guarde uma cópia das chaves fora do servidor: sem db.key o banco não abre.")


def checar_instancia(args):
    """Confere a segurança do CRM de um cliente antes do primeiro dado. Não mostra nem altera chaves."""
    base = args.pasta.resolve()
    falhas = []

    def item(ok, texto):
        print(("OK     " if ok else "FALHA  ") + texto)
        if not ok:
            falhas.append(texto)

    def modo(path, esperado):
        return path.exists() and not path.is_symlink() and path.stat().st_mode & 0o777 == esperado

    for pasta in ("dados", "private"):
        item(modo(base / pasta, 0o700), f"pasta {pasta}/ só do dono (0700)")
    for arquivo in ("private/db.key", "private/mfa.key", "painel.env"):
        item(modo(base / arquivo, 0o600), f"{arquivo} só do dono (0600)")
    env = {}
    if (base / "painel.env").exists():
        env = dict(l.split("=", 1) for l in (base / "painel.env").read_text().splitlines() if "=" in l)
    item(env.get("GF_PRIVATE_DIR") == str(base / "private"), "GF_PRIVATE_DIR aponta para as chaves desta instância")
    item(env.get("GF_PUBLIC_ORIGIN", "").startswith("https://"), "GF_PUBLIC_ORIGIN com https (endereço público)")
    item(all(o.startswith("https://") for o in env.get("GF_CAPTURA_ORIGENS", "https://").split(",")),
         "GF_CAPTURA_ORIGENS só com https")
    banco = Path(env.get("GF_SDR_DATA_DIR", base / "dados")) / "sdr.sqlite3"
    item(banco.exists() and banco.read_bytes()[:16] != b"SQLite format 3\0", "banco existe e está com cifra (SQLCipher)")
    caddy = base / "Caddyfile"
    item(caddy.exists() and "protocols tls1.3" in caddy.read_text(), "Caddyfile com HTTPS só em TLS 1.3")
    if (base / "private/backup.key").exists():
        item(modo(base / "private/backup.key", 0o600), "private/backup.key só do dono (0600)")
    else:
        print("AVISO  backup ainda não rodou (grupofranca-backup-cliente@.timer)")
    print("Resultado: " + ("OK" if not falhas else f"{len(falhas)} falha(s); não coloque dados de cliente ainda."))
    raise SystemExit(1 if falhas else 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="comando", required=True)
    commands.add_parser("chave", help="salva a chave OpenAI da voz").set_defaults(run=chave)
    sub = commands.add_parser("config", help="presença das variáveis de voz do servidor")
    sub.add_argument("--pid", type=int, help="PID do servidor; por padrão, detecta a porta 8780")
    sub.add_argument("--current", action="store_true", help="verifica o ambiente deste terminal")
    sub.set_defaults(run=config)
    sub = commands.add_parser("diagnostico", help="diagnóstico somente leitura")
    sub.add_argument("--online", action="store_true", help="consulta serviços externos sem criar chamadas")
    sub.set_defaults(run=diagnostico)
    sub = commands.add_parser("banco", help="consistência do banco")
    sub.add_argument("--banco", type=Path,
                     default=Path(os.getenv("GF_SDR_DATA_DIR") or Path.home() / "GrupoFrancaSDR") / "sdr.sqlite3")
    sub.set_defaults(run=banco)
    sub = commands.add_parser("cifrar-banco", help="cifra o banco e cria private/db.key (servidor parado)")
    sub.add_argument("--banco", type=Path,
                     default=Path(os.getenv("GF_SDR_DATA_DIR") or Path.home() / "GrupoFrancaSDR") / "sdr.sqlite3")
    sub.set_defaults(run=cifrar_banco)
    sub = commands.add_parser("reter-dados", help="LGPD: lista ou apaga contatos parados há mais de N meses")
    sub.add_argument("--meses", type=int, required=True)
    sub.add_argument("--apagar", action="store_true", help="apaga de verdade (sem volta)")
    sub.add_argument("--banco", type=Path,
                     default=Path(os.getenv("GF_SDR_DATA_DIR") or Path.home() / "GrupoFrancaSDR") / "sdr.sqlite3")
    sub.set_defaults(run=reter_dados)
    sub = commands.add_parser("alerta-seguranca", help="e-mail ao dono se houver muitas falhas de acesso")
    sub.add_argument("--teste", action="store_true", help="envia um e-mail de teste agora")
    sub.set_defaults(run=alerta_seguranca)
    sub = commands.add_parser("alerta-painel", help="e-mail ao dono quando o painel cai e quando volta")
    sub.add_argument("--url", default=f"http://127.0.0.1:{PORTA}", help="endereço do painel")
    sub.set_defaults(run=alerta_painel)
    sub = commands.add_parser("girar-chave-mfa", help="troca private/mfa.key sem recadastro (servidor parado)")
    sub.add_argument("--banco", type=Path,
                     default=Path(os.getenv("GF_SDR_DATA_DIR") or Path.home() / "GrupoFrancaSDR") / "sdr.sqlite3")
    sub.set_defaults(run=girar_chave_mfa)
    sub = commands.add_parser("exportar-banco", help="cópia sem cifra do banco (para o backup.sh)")
    sub.add_argument("banco", type=Path)
    sub.add_argument("destino", type=Path)
    sub.set_defaults(run=exportar_banco)
    commands.add_parser("microfone", help="sonda local de microfone").set_defaults(run=microfone)
    sub = commands.add_parser("agente-token", help="gera ou revoga o token de um agente (somente leitura do CRM)")
    sub.add_argument("nome", help="ex.: comercial, classificador")
    sub.add_argument("--escopos", default="", help="separados por vírgula; padrão: todos")
    sub.add_argument("--revogar", action="store_true")
    sub.add_argument("--arquivo", help="grava o token neste arquivo (0600) em vez de imprimir")
    sub.add_argument("--banco", type=Path,
                     default=Path(os.getenv("GF_SDR_DATA_DIR") or Path.home() / "GrupoFrancaSDR") / "sdr.sqlite3")
    sub.set_defaults(run=agente_token)
    sub = commands.add_parser("importar-leads", help="cria contatos novos de um CSV com o token de um agente")
    sub.add_argument("csv", type=Path)
    sub.add_argument("--token-arquivo", type=Path, default=Path.home() / ".config/grupofranca/luiza.token")
    sub.add_argument("--sem-email", action="store_true", help="aceita contato sem e-mail (telefone e coluna site continuam obrigatórios)")
    sub.set_defaults(run=importar_leads)
    sub = commands.add_parser("ligar-teste", help="liga para o SEU número (da lista de teste) pelo tronco SIP")
    sub.add_argument("numero", help="E.164, ex.: +5581999990000; precisa estar em GF_VOICE_TEST_PHONES")
    sub.add_argument("--segundos", type=int, default=120, help="desliga sozinho depois deste tempo (teto de custo)")
    sub.add_argument("--ambiente", default="~/.config/grupofranca/voz.env", help="arquivo com as variáveis (modo 600)")
    sub.set_defaults(run=ligar_teste)
    sub = commands.add_parser("nova-instancia", help="cria o CRM de um cliente: pasta, chaves e porta próprias")
    sub.add_argument("cliente", help="nome curto, ex.: clinica-arrecife")
    sub.add_argument("--porta", type=int, required=True)
    sub.add_argument("--dominio", help="endereço público do CRM, ex.: crm-clinica.seudominio.com.br (gera o bloco do Caddy)")
    sub.add_argument("--site", help="site do cliente que pode enviar o formulário, ex.: https://clinica.com.br")
    sub.add_argument("--raiz", type=Path, default=Path(os.getenv("GF_INSTANCIAS_DIR") or Path.home() / "GrupoFrancaClientes"))
    sub.set_defaults(run=nova_instancia)
    sub = commands.add_parser("checar-instancia", help="confere a segurança do CRM de um cliente antes do 1º dado")
    sub.add_argument("pasta", type=Path, help="pasta da instância, ex.: ~/GrupoFrancaClientes/clinica-x")
    sub.set_defaults(run=checar_instancia)
    sub = commands.add_parser("testes", help="testes do backend sem rede")
    sub.add_argument("padrao", nargs="?", default="test_*.py", help="padrão de arquivos de teste")
    sub.set_defaults(run=testes)
    args = parser.parse_args()
    if args.comando == "config" and args.pid is not None and args.current:
        parser.error("Use somente --pid ou --current.")
    args.run(args)


if __name__ == "__main__":
    main()
