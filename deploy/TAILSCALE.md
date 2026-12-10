# Fase 1 sem VPS: o CRM no seu computador, acessível pelo celular via Tailscale

Custo zero. O CRM continua rodando no seu computador; o Tailscale cria uma rede privada entre os
seus aparelhos, então só você (logado na sua conta) alcança o endereço. Nada fica aberto na internet.
Telefonia continua **desativada**.

## O que você faz (conta e instalação são suas)
1. Crie a conta em https://tailscale.com (pode entrar com Google/GitHub).
2. Instale no computador (Linux):
   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up
   ```
   O segundo comando mostra um link para você autorizar o computador na sua conta.
3. Instale o app Tailscale no celular e entre **com a mesma conta**.
4. No painel de administração do Tailscale (aba *DNS*), ligue **MagicDNS** e **HTTPS Certificates**.
   Anote o nome do computador, no formato `SEU-COMPUTADOR.NOME-DA-REDE.ts.net`.

## Ligar o CRM ao endereço do Tailscale
5. Publique a porta do CRM só para a sua rede privada (confira a sintaxe com `tailscale serve --help`,
   ela mudou entre versões):
   ```bash
   sudo tailscale serve --bg 8780
   ```
6. Suba o CRM avisando a origem pública, com o endereço do passo 4:
   ```bash
   cd ~/grupo-franca
   GF_SDR_DATA_DIR=$HOME/GrupoFrancaSDR GF_PUBLIC_ORIGIN=https://SEU-COMPUTADOR.NOME-DA-REDE.ts.net .venv/bin/python iniciar.py
   ```
   (Sem `GF_PUBLIC_ORIGIN` o CRM recusa o endereço novo com erro 400.)
7. No celular, com o Tailscale ligado, abra `https://SEU-COMPUTADOR.NOME-DA-REDE.ts.net`.

## Para não depender do terminal aberto
Use o serviço de usuário `grupofranca-local.service` deste diretório:
```bash
mkdir -p ~/.config/systemd/user
cp deploy/grupofranca-local.service ~/.config/systemd/user/
# edite GF_PUBLIC_ORIGIN dentro do arquivo
systemctl --user daemon-reload
systemctl --user enable --now grupofranca-local
loginctl enable-linger "$USER"   # mantém rodando sem sessão aberta
```

## Conferências
- `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8780/healthz` devolve `200` no computador.
- No celular, a página carrega com cadeado (HTTPS) e pede login e MFA.
- Com o Tailscale desligado no celular, o endereço **não** abre (é o esperado).
- O backup continua sendo o `deploy/backup.sh`; agende no cron e copie para fora do computador.

## Limites
- O computador precisa estar **ligado, acordado e com internet**. Se ele suspender, o CRM some do celular.
  Desligue a suspensão automática ou use um computador separado.
- Só aparelhos logados na sua conta Tailscale entram. Compartilhar com outra pessoa (gerente) exige
  convidá-la pela conta ou pelo recurso de compartilhamento do Tailscale.
- Isso serve para **usar o painel**. Receber chamadas da Twilio exige um endereço **público** (fase 2),
  que é outro passo, com domínio, e é onde aparece o custo.
