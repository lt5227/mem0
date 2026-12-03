# Clean, multi-architecture distribution build. No local runtime image is used.
ARG BASE_IMAGE=python:3.12-slim-bookworm@sha256:34386ef0cb081344d7ec1c103ba398e6e9f64e9ab3a1509accc92a4e24a07258
FROM ${BASE_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MEM0_TELEMETRY=false \
    HOME=/app/history MEM0_DIR=/app/history/.mem0
WORKDIR /opt/mem0-sdk
COPY source/sdk/ ./
COPY source/server/requirements.txt /tmp/server-requirements.txt
# Install the bundled SDK, not the hosted SDK release from PyPI.
RUN python -m pip install --no-cache-dir . && \
    python -c "from pathlib import Path; p=Path('/tmp/server-requirements.txt'); p.write_text('\n'.join(v for v in p.read_text().splitlines() if not v.strip().startswith('mem0ai'))+'\n')" && \
    python -m pip install --no-cache-dir -r /tmp/server-requirements.txt && \
    python -m pip check && \
    mkdir -p /app/history && chown -R 10001:10001 /app/history
WORKDIR /app
COPY source/server/ ./
LABEL org.opencontainers.image.title="Mem0 local shared-v2" \
      org.opencontainers.image.version="shared-v2-20261016" \
      org.opencontainers.image.licenses="Apache-2.0"
USER 10001:10001
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn main:app --host 0.0.0.0 --port 8000"]
