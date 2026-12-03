# Apply a main.py-only API fix to a verified local image (no dependency changes).
ARG BASE_IMAGE=mem0-server:official-core-20261016
FROM ${BASE_IMAGE}
COPY server/main.py /app/main.py
