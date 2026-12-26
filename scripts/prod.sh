#!/bin/sh
# Runs Docker Compose with the production files. Example: sh scripts/prod.sh ps
# ENV_FILE and PROJECT select a different installation. The test of the images uses them.
set -eu
cd "$(dirname "$0")/.."
exec docker compose -p "${PROJECT:-prooflead}" --env-file "${ENV_FILE:-.env.production}" \
  -f compose.yaml -f compose.production.yaml "$@"
