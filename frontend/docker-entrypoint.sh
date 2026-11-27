#!/bin/sh
set -eu

API_URL="${API_BASE_URL:-}"
# 剥离换行控制字符并转义反斜杠、双引号及尖括号，避免脚本注入
ESCAPED_URL=$(printf '%s' "$API_URL" | tr -d '\r\n' | sed 's/\\/\\\\/g; s/"/\\"/g; s/</\\u003c/g; s/>/\\u003e/g')

cat <<EOF > /usr/share/nginx/html/runtime-config.js
window.__TICKETFLOW_CONFIG__ = {
  apiBaseUrl: "${ESCAPED_URL}"
};
EOF
