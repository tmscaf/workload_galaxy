# Copyright (C) 2026 Troy Scafuro
# SPDX-License-Identifier: AGPL-3.0-only

# Database Galaxy: API + UI in one image. Runs as non-root with a read-only root filesystem.
#
# Built from the repository root, because the module uses the shared core package:
#   docker build -f modules/database/Dockerfile -t database-galaxy .
FROM python:3.12-slim

WORKDIR /app
COPY modules/database/collector/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY modules/database/VERSION ./VERSION
COPY core/py/galaxy_core ./galaxy_core
COPY modules/database/collector/dbgalaxy ./dbgalaxy
COPY modules/database/web ./web

# Version/build stamp (tools/deploy-k3s.sh passes these; defaults keep plain `docker build` working).
ARG DBGALAXY_VERSION=dev
ARG DBGALAXY_BUILD=local
LABEL org.opencontainers.image.title="database-galaxy" \
      org.opencontainers.image.version="${DBGALAXY_VERSION}" \
      org.opencontainers.image.revision="${DBGALAXY_BUILD}" \
      org.opencontainers.image.source="https://github.com/tmscaf/workload_galaxy" \
      org.opencontainers.image.licenses="AGPL-3.0-only"
ENV DBGALAXY_VERSION=${DBGALAXY_VERSION} \
    DBGALAXY_BUILD=${DBGALAXY_BUILD} \
    DBGALAXY_WEB_ROOT=/app/web \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN mkdir -p /data && chgrp -R 0 /app /data && chmod -R g=u /app /data
USER 1001
EXPOSE 8080
CMD ["uvicorn", "dbgalaxy.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
