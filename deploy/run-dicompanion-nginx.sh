#!/usr/bin/env bash
set -euo pipefail

PORT="${1:-80}"
CONTAINER_NAME="${CONTAINER_NAME:-dicompanion-static}"
SITE_DIR="${SITE_DIR:-/Users/sbr/Downloads/DIcompanion}"
CONF_FILE="${CONF_FILE:-/Users/sbr/Downloads/zhxARRICOMPANION2DI/deploy/nginx-di-companion.conf}"

docker run -d \
  --name "${CONTAINER_NAME}" \
  --restart always \
  -p "${PORT}:80" \
  -v "${SITE_DIR}:/usr/share/nginx/html/DIcompanion:ro" \
  -v "${CONF_FILE}:/etc/nginx/conf.d/default.conf:ro" \
  nginx:alpine
