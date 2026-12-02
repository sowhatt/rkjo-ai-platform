FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PIP_DISABLE_PIP_VERSION_CHECK=1
ENV PYTHONPATH=/app/domains/education:/app/domains/newsroom:/app/platform/kernel:/app/platform/api:/app/platform/worker

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl \
        fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

# requirements-prod.lock pins every package (with hashes) to the versions the
# CI suite runs against. Regenerate it with:
#   uv pip compile requirements-prod.txt -c requirements-test-lock.txt \
#     --python-version 3.12 --universal --generate-hashes --no-header \
#     -o requirements-prod.lock
COPY requirements-prod.lock .

RUN pip install --no-cache-dir --require-hashes \
    -r requirements-prod.lock

COPY platform ./platform
COPY domains/education ./domains/education
COPY domains/newsroom ./domains/newsroom
COPY scripts/rkjo_apps.py ./scripts/rkjo_apps.py
COPY scripts/newsroom_digest.py ./scripts/newsroom_digest.py
COPY deploy/docker-entrypoint.sh /usr/local/bin/rkjo-entrypoint

RUN useradd --create-home --uid 10001 rkjo \
    && chown -R rkjo:rkjo /app

USER rkjo

ENTRYPOINT ["rkjo-entrypoint"]
CMD ["python", "-m", "rkjo_worker.main"]
