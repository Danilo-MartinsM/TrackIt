#!/bin/sh
set -eu

if [ ! -s "${CUSTODIA_DB_PATH}" ]; then
    echo "ERRO: SQLite não encontrado em ${CUSTODIA_DB_PATH}. Envie seu backup para trackit-data/custodia.db antes de iniciar o TrackIT." >&2
    exit 1
fi

exec "$@"
