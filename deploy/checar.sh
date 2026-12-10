#!/usr/bin/env bash
# Checagem de saúde: sai com erro se o painel não responder. Use em monitor externo ou no cron.
# Uso: ./checar.sh https://crm.seu-dominio.example
url="${1:?informe a URL do painel}"
codigo=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$url/healthz")
[ "$codigo" = "200" ] && echo "painel ok" || { echo "painel fora do ar (HTTP $codigo)" >&2; exit 1; }
