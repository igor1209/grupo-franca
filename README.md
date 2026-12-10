<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.png">
    <img src="assets/logo.png" width="320" alt="Grupo França">
  </picture>
</p>

<h1 align="center">Grupo França: plataforma comercial e SDR</h1>

<p align="center">
  <em>Um humano, agentes de IA e nenhuma ação externa sem aprovação.</em>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.13-111111?style=flat-square" alt="Python 3.13">
  <img src="https://img.shields.io/badge/FastAPI-111111?style=flat-square" alt="FastAPI">
  <img src="https://img.shields.io/badge/React-111111?style=flat-square" alt="React">
  <img src="https://img.shields.io/badge/TypeScript-111111?style=flat-square" alt="TypeScript">
  <img src="https://img.shields.io/badge/SQLite-111111?style=flat-square" alt="SQLite">
  <img src="https://img.shields.io/badge/licen%C3%A7a-MIT-111111?style=flat-square" alt="Licença MIT">
</p>

---

CRM de uso interno (local, não é SaaS) com contatos, funil, agenda, WhatsApp e a assistente de voz **Luiza**. Agentes de IA propõem mudanças (temperatura do lead, fatos verificados); um humano aprova pela tela de Aprovações antes de qualquer coisa chegar ao CRM.

Backend FastAPI + SQLite; frontend React/TypeScript/Vite; ponte WhatsApp em Node.

> Projeto de uma empresa em construção, sem vínculo com os provedores citados. Telefonia está desativada por padrão.

## Requisitos
Python 3.13+, Node 20+, Chromium ou Firefox. Linux (Kali) é o ambiente de referência.

## Instalação
```bash
python3 -m venv --system-site-packages .venv && . .venv/bin/activate
pip install -r requirements.txt            # produção e testes
(cd frontend && npm ci)
(cd whatsapp_bridge && npm ci)             # só se usar WhatsApp
```

## Execução
```bash
export GF_SDR_DATA_DIR=~/GrupoFrancaSDR     # diretório de dados EXISTENTE (contém sdr.sqlite3); nunca um vazio
(cd frontend && npm run build)
python iniciar.py                           # http://127.0.0.1:8780 ; Ctrl+C para parar
```
O banco é cifrado em repouso (SQLCipher, chave em `private/db.key`). Instalação nova ou banco antigo sem cifra: pare o servidor e rode `python ferramentas.py cifrar-banco`. Perder `db.key` = perder o banco; os backups `.gpg` (`deploy/backup.sh`) abrem com `private/backup.key`. Guarde as duas chaves fora da máquina.
Porta 8780 ocupada = outra instância rodando; pare-a antes (`ss -ltnp | grep 8780`).

## Testes
```bash
python ferramentas.py testes                # backend, sem rede (unittest)
(cd frontend && npm test && npm run build)  # vitest + tsc + vite
```
O comando `testes` redireciona `diagnostics/voice_events.log` e `diagnostics/security.log` para pastas temporárias
(`GF_VOICE_EVENT_LOG`, `GF_SECURITY_LOG`).

## Estrutura
| Pasta/arquivo | Responsabilidade |
|---|---|
| `backend/main.py` | App FastAPI, middleware (sessão, origem, token), montagem das rotas |
| `backend/team.py`, `mfa.py`, `security.py` | Usuários, sessões, permissões, MFA TOTP, cabeçalhos/CSP, rate limit, log de segurança |
| `backend/commercial.py`, `core.py`, `franca_ai.py` | Leads, funil, cadências, SDR por texto (`commercial.py` inclui `WorkspaceStore` e `CommercialService`) |
| `backend/google_accounts.py`, `calendar_view.py`, `whatsapp.py` | Integrações Google Agenda e WhatsApp |
| `backend/voice/` | Voz (ver abaixo) |
| `frontend/src/` | Interface (`App.tsx` navegação; `Platform.tsx`, `Workplace.tsx`, `Voice.tsx`, `LuizaLive.tsx`…) |
| `diagnostics/` | Logs locais e sonda de microfone (não versionar conteúdo sensível) |
| `iniciar.py` | Inicia a plataforma (`--publica`: entrada pública de voz, 8781) |
| `ferramentas.py` | Utilitários: `chave`, `config`, `diagnostico`, `banco`, `microfone`, `testes` (`python ferramentas.py --help`) |

## Arquitetura
- **Backend** `backend/`: `main.py` (FastAPI, middleware de sessão/origem/CSRF), `team.py` (usuários, sessões, permissões), `commercial.py` (leads, funil, cadências), `core.py`, `franca_ai.py`, `google_accounts.py` + `calendar_view.py`, `whatsapp.py` + `whatsapp_bridge/` (Node), `mfa.py`, `security.py`.
- **Voz** `backend/voice/`: `config`, `policy`, `store` (SQLite `voice_*`), `migration`, `worker` (despachante com lease), `providers` (Twilio/OpenAI), `public` (entrada pública assinada), `stream` (Twilio Media Streams ↔ OpenAI Realtime), `tools`, `api`, `live` (Luiza).
- **Luiza no navegador** (GPT-Live por WebRTC): `frontend/src/liveVoice.ts` ↔ `POST /api/voice-live/session|stop` (`backend/voice/live.py`) ↔ OpenAI `/v1/live/sessions`. O servidor guarda a chave e só troca SDP; o áudio não passa por ele. Interrupção é do modelo (full duplex). Sem ferramentas na fase 1; watchdog de 5 s/25 s no cliente.
- **Persistência** SQLite em `GF_SDR_DATA_DIR`. **Logs**: `diagnostics/voice_events.log` (`GF_VOICE_EVENT_LOG`) e `diagnostics/security.log` (`GF_SECURITY_LOG`); os testes redirecionam ambos.
- **Telefonia**: código completo, desativado por controle do banco (`voice_control.enabled=0`).

## Voz
- **Luiza (GPT-Live, WebRTC)** — única opção de conversa pelo navegador. `backend/voice/live.py` + `frontend/src/liveVoice.ts` + `LuizaLive.tsx`.
- `live.py` reúne a rota, o controle de quem pode iniciar (cookie, permissão `voice`, MFA, roteiro aprovado, operação pausada), os erros sem segredos e o log de eventos só com metadados.
- Telefonia (Twilio): `stream.py`, `public.py`, `worker.py`, `providers.py`, `store.py` — **desativada** (`voice_control.enabled=0`, `TELEPHONY_HOLD`).

### Como a Luiza conversa (sem expor credenciais)
1. O navegador pede o microfone e cria uma oferta WebRTC (SDP) com um canal de dados `oai-events`.
2. A oferta vai para `POST /api/voice-live/session` do **nosso** servidor (com cookie e `X-SDR-Token`).
3. O servidor valida a sessão e chama `POST https://api.openai.com/v1/live/sessions` com a chave **do servidor**; devolve só o SDP de resposta e um `cid`.
4. O áudio flui navegador ↔ OpenAI. Ao encerrar, `POST /api/voice-live/stop` registra tipos de evento e latências (nunca falas).
A chave nunca chega ao navegador. Configuração (variáveis de ambiente do processo do servidor): `GF_VOICE_OPENAI_API_KEY` (obrigatória),
`GF_LIVE_MODEL` (padrão `gpt-live-1.1`), `GF_LIVE_VOICE` (`bossa`|`tempo`|`marin`, padrão `bossa`).
Fase 2a (desligada por padrão): `GF_LIVE_TOOLS=1` + um contato escolhido na tela faz a Luiza delegar a um modelo de backend (`GF_LIVE_DELEGATE_MODEL`, padrão `gpt-5.6-terra`, o citado na documentação) e registrar, durante a chamada, o que o contato diz (`record_info`: empresa, atividade, dificuldade, processo, interesse, decisor, prazo, próximo passo). **O servidor calcula a temperatura**: frio 0–2 informações, morno 3–5, quente 6–8 (`commercial.temperature`). Também `suggest_whatsapp`: com autorização do contato, deixa uma nota para o vendedor confirmar o envio na página WhatsApp. Não agenda, não envia mensagem sozinha e não altera o contato.

## Manutenção
- Antes de alterar: leia a seção Arquitetura acima; escreva o teste que falha primeiro.
- Não relaxe CSP, origem, token, MFA, prazo absoluto de sessão nem sessão única de voz sem registrar a decisão.
- Validação semântica de data/hora falada está **bloqueada**.
- Arquivos grandes candidatos a divisão futura (não alterados por falta de necessidade comprovada): `Platform.tsx`, `commercial.py`, `Workplace.tsx`, `voice/store.py`, `Voice.tsx`.

## Privacidade

O banco (`sdr.sqlite3`), o `.env`, o diretório `private/` e os logs locais ficam fora do Git (ver `.gitignore`). Os testes usam apenas dados fictícios. Não versione dados de contatos reais.

## Licença

[MIT](LICENSE)

---

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.png">
    <img src="assets/logo.png" width="200" alt="Grupo França">
  </picture>
</p>
