#!/usr/bin/env bash
# Backup cifrado (AES-256, gpg) do SQLite, com teste de restauração e retenção de 14 dias.
# Uso: GF_SDR_DATA_DIR=/var/lib/grupofranca ./backup.sh   (agende no cron ou em um timer systemd)
# Restaurar: gpg --batch --pinentry-mode loopback --passphrase-file CHAVE -o sdr.sqlite3 -d ARQUIVO.gpg
# Guarde uma cópia da CHAVE fora desta máquina: sem ela o backup não abre.
# O arquivo restaurado sai SEM cifra: para voltar a usá-lo, mova private/db.key para o lado e rode `ferramentas.py cifrar-banco`.
set -euo pipefail
umask 077
# Sem estas ferramentas o teste de restauração falharia e apagaria o backup do dia como "corrompido".
for ferramenta in gpg sqlite3 tar; do
  command -v "$ferramenta" >/dev/null || { echo "ferramenta ausente: $ferramenta (instale antes do backup)" >&2; exit 1; }
done
dados="${GF_SDR_DATA_DIR:?defina GF_SDR_DATA_DIR}"
destino="${GF_BACKUP_DIR:-$dados/backups}"
# Instância de cliente: chave na pasta privada dela (GF_PRIVATE_DIR), nunca a do painel do dono.
chave="${GF_BACKUP_KEY:-${GF_PRIVATE_DIR:-$(cd "$(dirname "$0")/.." && pwd)/private}/backup.key}"
mkdir -p "$destino"
chmod 700 "$destino"
if [ ! -s "$chave" ]; then
  # Já existem backups cifrados: gerar outra chave esconderia a perda da antiga.
  ! compgen -G "$destino/sdr-*.gpg" >/dev/null || { echo "chave ausente: $chave" >&2; exit 1; }
  mkdir -p "$(dirname "$chave")"
  head -c 32 /dev/urandom | base64 > "$chave"
  echo "chave nova em $chave: copie para fora desta máquina" >&2
fi
tmp="$(mktemp -d "$destino/.tmp.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT
gpg_chave=(gpg --batch --quiet --pinentry-mode loopback --passphrase-file "$chave")
arquivo="$destino/sdr-$(date +%Y%m%d-%H%M%S).sqlite3.gpg"
app="$(cd "$(dirname "$0")/.." && pwd)"
"${GF_PYTHON:-$app/.venv/bin/python}" "$app/ferramentas.py" exportar-banco "$dados/sdr.sqlite3" "$tmp/copia"
"${gpg_chave[@]}" --symmetric --cipher-algo AES256 -o "$arquivo" "$tmp/copia"
"${gpg_chave[@]}" -o "$tmp/volta" --decrypt "$arquivo"
[ "$(sqlite3 "$tmp/volta" 'pragma integrity_check')" = "ok" ] || { echo "backup corrompido: $arquivo" >&2; rm -f "$arquivo"; exit 1; }
echo "backup ok: $arquivo"
# Opcional: arquivos fora do Git (anotações locais), caminhos relativos ao projeto separados por espaço.
# Ex.: GF_BACKUP_EXTRA="ESTADO.md CHANGELOG.md docs/historico"
if [ -n "${GF_BACKUP_EXTRA:-}" ]; then
  read -ra extras <<< "$GF_BACKUP_EXTRA"
  notas="$destino/notas-$(date +%Y%m%d-%H%M%S).tar.gpg"
  tar -C "$app" -cf "$tmp/notas.tar" -- "${extras[@]}"
  "${gpg_chave[@]}" --symmetric --cipher-algo AES256 -o "$notas" "$tmp/notas.tar"
  "${gpg_chave[@]}" --decrypt "$notas" | tar -t >/dev/null || { echo "backup das notas corrompido: $notas" >&2; rm -f "$notas"; exit 1; }
  echo "backup ok: $notas"
fi
find "$destino" \( -name 'sdr-*.sqlite3.gpg' -o -name 'notas-*.tar.gpg' \) -mtime +14 -delete
