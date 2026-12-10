# Fase 2: telefonia (ligar e receber), sem VPS e sem domínio

Nada aqui foi executado. A trava `TELEPHONY_HOLD = True` (em `backend/voice/config.py`) continua ligada:
enquanto ela estiver assim, **nenhuma ligação sai** e uma chamada recebida só ouve "atendimento
indisponível" e desliga. Tirar a trava é uma decisão sua, passo 6.

## Como a chamada chega ao seu computador
Twilio ──HTTPS──► `https://SEU-COMPUTADOR.NOME-DA-REDE.ts.net:8443` (Tailscale Funnel) ──► `127.0.0.1:8781`
(entrada de voz). Essa entrada expõe **só** `/twilio/*`, valida a assinatura da Twilio em toda
requisição e não tem painel nem login. O painel continua só na sua rede privada (porta 443, Serve).

## O que você faz (contas, dinheiro e documentos são seus)
1. **Twilio:** crie a conta e compre um número. Número brasileiro costuma exigir cadastro e documentos
   da empresa; para prospecção, confirme a regra da Anatel sobre o prefixo do número antes de comprar.
2. **Funnel:** no painel do Tailscale, habilite o Funnel para este computador. Depois publique **só** a
   porta da voz, em outra porta do mesmo endereço:
   ```bash
   sudo tailscale funnel --bg --https=8443 8781
   ```
3. **Segredos:** crie `~/.config/grupofranca/voz.env` (modo 600, fora do Git), com os valores que a
   Twilio e a OpenAI mostram nas contas de vocês. Eu não leio nem guardo esse arquivo:
   ```
   GF_SDR_DATA_DIR=$HOME/GrupoFrancaSDR
   GF_VOICE_TWILIO_ACCOUNT_SID=AC...
   GF_VOICE_TWILIO_AUTH_TOKEN=...
   GF_VOICE_FROM=+55...            # o número comprado, em formato internacional
   GF_VOICE_PUBLIC_URL=https://SEU-COMPUTADOR.NOME-DA-REDE.ts.net:8443
   # GF_VOICE_OPENAI_API_KEY só se NÃO existir private/openai.key (a entrada de voz usa a mesma chave do painel)
   GF_VOICE_FORWARD_TO=+55...      # seu celular, para onde as chamadas recebidas tocam
   GF_VOICE_TEST_PHONES=+55...     # só estes números podem receber ligação de teste
   GF_VOICE_TELEPHONY=on           # destrava a telefonia; apague a linha para travar de novo
   ```
4. **Serviço da entrada de voz:** copie `grupofranca-voz.service` (este diretório) para
   `~/.config/systemd/user/` e rode `systemctl --user enable --now grupofranca-voz`.
5. **Twilio:** no número, em "A call comes in", aponte para `https://SEU-COMPUTADOR.NOME-DA-REDE.ts.net:8443/twilio/incoming`
   (método POST).
6. **Teste com a trava ligada:** ligue para o número. Você deve ouvir "O atendimento ... não está
   disponível" e a chamada cair. Isso prova a assinatura e o caminho público, e custa 1 minuto de Twilio.
7. **Receber no seu celular:** a trava abre com `GF_VOICE_TELEPHONY=on` no `voz.env` (o código continua
   travado por padrão). Reinicie os dois serviços; a chamada recebida passa a tocar em `GF_VOICE_FORWARD_TO`.
8. **Ligar:** continua exigindo, além da trava, a ativação no painel, a política de limites e o teste
   controlado. Primeiro só para `GF_VOICE_TEST_PHONES`.

## Antes de ligar para contato frio (issue #5)
- Base legal da LGPD e opt-out funcionando.
- Lista "Não Me Perturbe" do Procon e a regra do prefixo da Anatel.
- Sem isso, não ligue para quem não pediu contato.

## Limites
- O Funnel é do Tailscale: confira os limites de banda e se o WebSocket do áudio passa; **não testei**.
- O computador precisa ficar ligado e acordado para atender. Desligado, a chamada cai.
- A chamada recebida **não é registrada** no CRM ainda: hoje só toca no seu celular.
- O assistente atender a chamada recebida (em vez de tocar no celular) não existe; é trabalho novo.

## Decisão registrada: Twilio agora, operadora brasileira depois
Por ora a Twilio (paga por minuto) basta para testar o fluxo. **Vai ser preciso trocar** para uma operadora
brasileira quando for prospectar de verdade, por causa do número: a Twilio não vende número local
brasileiro a pessoa física, e ligação ativa tem a regra do prefixo 0303 da Anatel.

Ao trocar, o caminho mais enxuto é a **Realtime API da OpenAI por SIP**: o tronco SIP da operadora aponta
para a OpenAI (`sip:PROJECT_ID@sip.api.openai.com;transport=tls`) e o servidor só aceita a chamada pelo
webhook `realtime.call.incoming`, o que dispensa a ponte de áudio própria (`stream.py`). Ainda não
verificado: como originar chamada de **saída** e o formato exato do webhook. Perguntar à operadora:
DID para CNPJ, tronco SIP com TLS e G.711, como originar saída, tarifa por minuto (celular e fixo) e 0303.
Até lá, o código da Twilio fica como está e a trava `TELEPHONY_HOLD` segue ligada.

## Caminho SIP (sem Twilio): VoIPVoIP/Zadarma + OpenAI Live
A conta na VoIPVoIP usa o servidor `sip.zadarma.com` (é a infraestrutura da Zadarma, que documenta TLS na
porta 5061 com SRTP). A OpenAI origina a chamada por esse tronco; não precisa de Funnel nem de ponte de áudio.

1. No `~/.config/grupofranca/voz.env` (modo 600), além da trava, ponha o login e a senha do painel da
   operadora (Configurações SIP) **só nesse arquivo**, nunca em conversa:
   ```
   GF_VOICE_TELEPHONY=on
   GF_VOICE_TRUNK_URL=sips:sip.zadarma.com:5061
   GF_VOICE_TRUNK_USER=<login SIP>
   GF_VOICE_TRUNK_PASSWORD=<senha SIP>
   GF_VOICE_FROM=+55...             # o número que aparece como CallerID na operadora
   GF_VOICE_TEST_PHONES=+55...      # o SEU celular; só ele recebe a ligação de teste
   ```
2. Ligue para o seu celular, com teto de 2 minutos:
   ```bash
   .venv/bin/python ferramentas.py ligar-teste +55SEUNUMERO --segundos 120
   ```
   O comando recusa se a trava estiver ligada, se o número não estiver na lista de teste, ou se faltar variável.
   Mostra os eventos (`transport.ringing`, `transport.answered`...) e desliga sozinho no tempo definido.

Não verificado: se a operadora aceita o INVITE com usuário e senha vindo da OpenAI, se negocia SRTP SDES e se o
corpo do `POST /v1/live/sessions` está exato. O primeiro teste responde isso; um erro da OpenAI aparece com a
senha e a chave escondidas.
