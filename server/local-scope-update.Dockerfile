# Apply a dependency-free API compatibility update to a verified local image.
# For portable images, pass the corresponding clean, data-free base image.
ARG BASE_IMAGE=mem0-server:shared-v2-20261016
FROM ${BASE_IMAGE}
COPY server/routers/shared_memory.py /app/routers/shared_memory.py
