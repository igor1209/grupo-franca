# Implantação em servidor (fase 1: painel, sem telefonia)

Nada aqui foi executado. São exemplos para você revisar. A telefonia continua **desativada**;
ligar e receber chamadas é a fase 2, que só começa com sua autorização.

## O que precisa existir antes (feito por você)
- Uma VPS Linux com acesso por chave SSH (sem senha) e firewall liberando só 22, 80 e 443.
- Um domínio apontando para o IP da VPS (registro A), por exemplo `crm.seu-dominio.example`.

## Passos
1. **Usuário e pastas**
   ```bash
   sudo useradd --system --home /opt/grupofranca --shell /usr/sbin/nologin grupofranca
   sudo mkdir -p /opt/grupofranca /var/lib/grupofranca /etc/grupofranca
   sudo chown -R grupofranca:grupofranca /opt/grupofranca /var/lib/grupofranca
   ```
2. **Código e interface compilada.** Copie o repositório para `/opt/grupofranca/app`.
   Compile a interface antes (`cd frontend && npm ci && npm run build`) e leve a pasta `frontend/dist`;
   o servidor se recusa a subir sem ela. Crie o ambiente Python em `/opt/grupofranca/venv` e instale
   `requirements.txt`.
3. **Banco.** Copie um backup do seu banco atual para `/var/lib/grupofranca/sdr.sqlite3`
   (dono `grupofranca`, modo 600). **Não exponha o servidor com banco vazio**: a tela de primeiro
   acesso cria o gerente para quem chegar primeiro.
4. **Configuração.** Copie `painel.env.example` para `/etc/grupofranca/painel.env` (modo 600), ajuste
   `GF_PUBLIC_ORIGIN` para o seu domínio em `https://`. Chaves ficam só nesse arquivo.
5. **Serviço.** Copie `grupofranca-painel.service` para `/etc/systemd/system/`, depois
   `sudo systemctl enable --now grupofranca-painel`.
6. **HTTPS.** Instale o Caddy, use o `Caddyfile` (com o seu domínio) e `sudo systemctl reload caddy`.
7. **Backup.** Agende `backup.sh` todo dia (cron ou timer) e **teste restaurar** uma vez em outra pasta.
8. **Monitor.** Aponte um monitor externo para `checar.sh https://seu-dominio` (ou `/healthz`).
9. **Alertas por e-mail.** Preencha `private/alerta.env` (`GF_ALERT_EMAIL`, SMTP e senha de app) e ative os
   timers de usuário `grupofranca-alerta` (falhas de acesso) e `grupofranca-saude` (painel caiu/voltou).
   Teste com `ferramentas.py alerta-seguranca --teste`.

## Conferências antes de usar
- `https://seu-dominio/healthz` responde 200; `http://` redireciona para `https://`.
- Entrar com MFA ativo (o gerente precisa ter o autenticador configurado).
- Outro `Host` ou outra `Origin` recebe 400 ou 403 (a aplicação recusa por padrão).
- O painel **não** abre pela porta 8781 nem expõe `/api` fora do proxy.

## Limites que continuam valendo
- Uma instância atende **uma** organização: não há isolamento entre empresas no mesmo banco.
- O banco é SQLite em disco da VPS; o backup diário é sua única proteção contra perda de disco.
  Copie os backups para fora da VPS.
- O servidor trata uma ação por vez; muitos usuários simultâneos vão ver pequenas esperas.
