# Web image. Build context is frontend/:
#   docker build -f frontend/Dockerfile --build-arg VITE_API_URL=<api url> frontend
#   make web-image                                      (ACR build, see infra/azure/README.md)
# Vite bakes VITE_API_URL into the bundle, so the image targets one API.
# No BuildKit-only syntax, so ACR Tasks can build it.

FROM node:24.22.3-trixie-slim AS build

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG VITE_API_URL
RUN test -n "$VITE_API_URL" || { echo "VITE_API_URL is required"; exit 1; }
RUN npm run build


# Runs as a non-root user and listens on 8080.
FROM nginxinc/nginx-unprivileged:1.30.6-alpine

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 8080
