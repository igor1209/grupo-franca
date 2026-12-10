#!/usr/bin/env bash
# Checagem mensal de falhas conhecidas nas bibliotecas (PyPI/OSV e registro npm). Só lê; não atualiza nada.
# Manda para fora apenas nomes e versões das bibliotecas. Relatório: diagnostics/auditoria-AAAAMM.txt
# A última linha resume o resultado; confira e atualize à mão.
set -uo pipefail
umask 077
app="$(cd "$(dirname "$0")/.." && pwd)"
saida="$app/diagnostics/auditoria-$(date +%Y%m).txt"
mkdir -p "$app/diagnostics"
falhas=0
{
  echo "== $(date -Is) Python (requirements.txt)"
  "$app/.venv/bin/pip-audit" -r "$app/requirements.txt" --no-deps --disable-pip 2>&1 | grep -v WARNING || falhas=1
  for pasta in frontend whatsapp_bridge; do
    echo "== npm $pasta (só o que roda em produção)"
    (cd "$app/$pasta" && npm audit --omit=dev 2>&1) || falhas=1
  done
  [ "$falhas" = 0 ] && echo "RESUMO: nenhuma falha conhecida" || echo "RESUMO: HÁ FALHAS, ver acima"
} > "$saida"
tail -1 "$saida"
