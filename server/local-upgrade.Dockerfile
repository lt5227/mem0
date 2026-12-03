# Reuse an already validated local runtime. Pass the retained rollback tag when
# upgrading so dependencies, source and SDK still get installed explicitly.
ARG BASE_IMAGE=mem0-server:local
FROM ${BASE_IMAGE}

WORKDIR /app
COPY server/requirements.txt /tmp/mem0-server-requirements.txt
RUN pip install --no-cache-dir -r /tmp/mem0-server-requirements.txt

WORKDIR /app/packages
COPY pyproject.toml README.md ./
COPY mem0 ./mem0
RUN pip install --no-cache-dir -e '.[graph]' && pip check

WORKDIR /app
COPY server .
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn main:app --host 0.0.0.0 --port 8000"]
