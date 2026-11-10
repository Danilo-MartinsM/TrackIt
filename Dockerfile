FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=America/Fortaleza \
    CUSTODIA_ENV=production \
    CUSTODIA_DB_PATH=/data/custodia.db

WORKDIR /app

# A aplicação não precisa executar como root. O UID fixo também permite
# preparar corretamente o diretório SQLite persistente no host da VM.
RUN groupadd --system --gid 10001 trackit \
    && useradd --system --uid 10001 --gid trackit --home-dir /app trackit

ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./requirements.txt
RUN pip install --upgrade pip \
    && pip install -r requirements.txt \
    && pip check

COPY --chown=trackit:trackit . /app
RUN mkdir -p /data /app/qrcodes \
    && chown -R trackit:trackit /data /app/qrcodes \
    && chmod 0755 /app/docker-entrypoint.sh

USER 10001:10001

EXPOSE 8000

# Recusa iniciar uma base vazia caso o volume SQLite não tenha sido preparado.
ENTRYPOINT ["/app/docker-entrypoint.sh"]

# O app só fica acessível na rede interna do Compose; o Caddy recebe HTTPS.
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*", "--no-server-header"]
