# Caddy: HTTPS (automatic certificates), static frontend, reverse proxy to the backend.
# Build from the repo root: docker build -f deploy/web.Dockerfile .
FROM node:24-alpine AS build
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM caddy:2-alpine
COPY deploy/Caddyfile /etc/caddy/Caddyfile
COPY --from=build /src/dist /srv
