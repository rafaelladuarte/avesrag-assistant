# A API e a página do beta do AvesRAG num container (o `servir`).
#
# Só o assistant: o builder monta o banco fora daqui e não entra na imagem (o que o assistant
# usa dele está replicado em `avesrag_assistant.comum` e em `config/compartilhado/`). O banco é
# o MongoDB do builder (local) ou o Atlas, pela MONGODB_URI. Ver o docker-compose.yml.

# --- dependências: o Poetry instala só o grupo principal, pelo poetry.lock -------------------
FROM python:3.13-slim AS dependencias

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    POETRY_VIRTUALENVS_IN_PROJECT=true \
    POETRY_NO_INTERACTION=1

RUN pip install poetry==2.3.2

WORKDIR /app
COPY pyproject.toml poetry.lock README.md ./
RUN poetry install --only main --no-root

COPY src ./src
RUN poetry install --only main

# --- imagem final: o ambiente pronto, sem o Poetry ---------------------------------------------
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" \
    ARMAZENAMENTO=mongo

RUN useradd --create-home --uid 1000 avesrag
WORKDIR /app

COPY --from=dependencias /app/.venv ./.venv
COPY --from=dependencias /app/src ./src
COPY config ./config
# `reports/` só recebe o que o armazenamento em arquivo gravaria; com ARMAZENAMENTO=mongo
# (o padrão da imagem) fica vazio.
RUN mkdir -p reports && chown avesrag:avesrag reports

USER avesrag
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/saude', timeout=4)"

CMD ["avesrag-assistant", "servir", "--host", "0.0.0.0", "--porta", "8000", "--sessoes", "mongo"]
