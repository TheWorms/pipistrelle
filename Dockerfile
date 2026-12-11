# Pipistrelle : image de production (amd64 ; arm64 avec docker buildx).
# Étape 1 : dépendances dans un environnement virtuel isolé.
FROM python:3.12-slim AS dependances
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.txt /tmp/requirements.txt
RUN python -m venv /opt/venv && /opt/venv/bin/pip install -r /tmp/requirements.txt

# Étape 2 : image finale, sans outils de compilation, utilisateur non-root.
FROM python:3.12-slim
ARG PIPISTRELLE_UID=1000
ARG PIPISTRELLE_GID=1000
RUN apt-get update && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd -g "${PIPISTRELLE_GID}" pipistrelle \
    && useradd -u "${PIPISTRELLE_UID}" -g pipistrelle -d /app -s /usr/sbin/nologin pipistrelle
COPY --from=dependances /opt/venv /opt/venv
# Client Docker et docker compose (binaires statiques) : servent seulement au pilotage des services optionnels
# depuis l'interface, quand docker-compose.pilotage.yml est activé (voir .env.example).
COPY --from=docker:29-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker:29-cli /usr/local/libexec/docker/cli-plugins/docker-compose /usr/local/libexec/docker/cli-plugins/docker-compose
WORKDIR /app
COPY pipistrelle ./pipistrelle
COPY config.toml ./config.toml
RUN mkdir -p /app/data && chown pipistrelle:pipistrelle /app/data
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TZ=Europe/Paris \
    PIPISTRELLE_DATA=/app/data PIPISTRELLE_CONFIG=/app/config.toml PIPISTRELLE_HOST=0.0.0.0 PIPISTRELLE_PORT=8080
USER pipistrelle
EXPOSE 8080
VOLUME ["/app/data"]
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PIPISTRELLE_PORT', '8080') + '/health', timeout=4)"]
CMD ["python", "-m", "pipistrelle", "serve"]
