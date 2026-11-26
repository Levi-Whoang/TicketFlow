#!/bin/sh
set -eu

API_URL="${API_BASE_URL:-}"
ESCAPED_URL=$(printf '%s' "$API_URL" | sed 's/\\/\\\\/g; s/"/\\"/g')

cat <<EOF > /usr/share/nginx/html/runtime-config.js
window.__TICKETFLOW_CONFIG__ = {
  apiBaseUrl: "${ESCAPED_URL}"
};
EOF
