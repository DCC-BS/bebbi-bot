FROM node:24-alpine
RUN apk add --no-cache openssl
WORKDIR /app
COPY server.mjs .
RUN mkdir -p /cache && chown node:node /cache
USER node
ENV PKG_CACHE_DIR=/cache
# 80 and 443: the guest's connections (through the Wisp server; binding them
# as a non-root user needs net.ipv4.ip_unprivileged_port_start=0). In
# Kubernetes PKG_GUEST_HTTP_PORT=8081 and PKG_GUEST_HTTPS_PORT=8443 instead,
# and the Service maps 80 and 443 to them. 8080: Caddy and the Wisp server
# (/ca.crt, /hosts).
EXPOSE 80 443 8080 8081 8443
HEALTHCHECK --interval=30s --timeout=3s CMD wget -qO- http://127.0.0.1:8080/healthz >/dev/null || exit 1
CMD ["node", "server.mjs"]
