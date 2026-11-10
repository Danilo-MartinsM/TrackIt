#!/bin/sh
# Gera a cópia diária do banco e a envia para fora da VM. Roda como root pelo cron.
# O link de envio fica em .backup-externo.env, fora do Git; veja OPERACAO_VM_ORACLE.md.
set -eu

cd "$(dirname "$0")/.."
. ./.backup-externo.env
: "${BACKUP_PAR_URL:?Defina BACKUP_PAR_URL em .backup-externo.env}"

saida=$(docker compose exec -T trackit python /app/scripts/backup_sqlite.py --diario)
nome=$(basename "${saida##*Backup criado: }")

# --fail transforma erro HTTP em falha do script, que fica registrada no log do cron.
curl --fail --silent --show-error --retry 3 --retry-delay 30 --max-time 900 \
    --upload-file "trackit-data/backups/$nome" "${BACKUP_PAR_URL%/}/$nome"

echo "$(date -Iseconds) Backup enviado: $nome"
