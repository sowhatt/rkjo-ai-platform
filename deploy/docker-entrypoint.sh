#!/bin/sh
# Container entrypoint: refuse to start a production process with weak secrets.
# RKJO_GUARD_ROLE names the process (api, worker, results, outbox, migrate).
# Outside APP_ENV=production the guard only prints a line and lets it start.
set -eu

if [ -n "${RKJO_GUARD_ROLE:-}" ]; then
    python -m rkjo_kernel.config.production_guard --role "$RKJO_GUARD_ROLE"
fi

exec "$@"
