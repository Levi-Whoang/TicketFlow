# syntax=docker/dockerfile:1.7

FROM node:22-alpine AS builder

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY . .
RUN npm run build


FROM nginxinc/nginx-unprivileged:1.27-alpine AS runtime

USER root
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=builder /app/dist /usr/share/nginx/html
COPY docker-entrypoint.sh /docker-entrypoint.d/40-ticketflow-runtime-config.sh
RUN sed -i 's/\r$//' /docker-entrypoint.d/40-ticketflow-runtime-config.sh && \
    chmod +x /docker-entrypoint.d/40-ticketflow-runtime-config.sh && \
    chown -R nginx:nginx /usr/share/nginx/html
USER nginx

EXPOSE 8080

HEALTHCHECK --interval=10s --timeout=3s --retries=6 --start-period=5s \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/ || exit 1
