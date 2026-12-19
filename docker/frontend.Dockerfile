# Stage 1: Build Vite React application
# Node major must match CI (setup-node) and .nvmrc; tests/unit/test_runtime_versions.py checks it.
FROM node:25-alpine AS builder
WORKDIR /app

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend ./
ARG VITE_API_BASE_URL=""
ENV VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN npm run build

# Stage 2: Serve with Nginx Alpine
FROM nginx:alpine
# Pull Alpine security fixes released after the base image was built
# (e.g. zlib, busybox), so the image scan gate stays green.
RUN apk upgrade --no-cache
COPY --from=builder /app/dist /usr/share/nginx/html
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80
CMD ["nginx", "-g", "daemon off;"]
