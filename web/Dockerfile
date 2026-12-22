# syntax=docker/dockerfile:1
# Node.js is always the current LTS line. NODE_MAJOR is its major version: CI passes the major of `node:lts`
# (app-images.yml), the default is only for local builds. Distroless has no `lts` tag, hence the explicit major.
# Build stages use the Alpine image (npm is needed there only); the runtime is distroless: node and its runtime
# libraries, no shell, no package manager, no npm.
ARG NODE_MAJOR=26
# The JS build output is platform independent, so build it on the builder's own architecture
# (running vite/rollup native binaries under QEMU crashes with exit 132). Only the small
# production dependency install runs per target platform.
FROM --platform=$BUILDPLATFORM node:${NODE_MAJOR}-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM node:${NODE_MAJOR}-alpine AS deps
WORKDIR /app
COPY package*.json ./
RUN npm ci --omit=dev --ignore-scripts

# Distroless images are rebuilt by Google when Debian ships fixes; CI's --pull picks up the newest one.
FROM gcr.io/distroless/nodejs${NODE_MAJOR}-debian13:nonroot
WORKDIR /app
ENV NODE_ENV=production PORT=3000
COPY --from=deps /app/node_modules ./node_modules
COPY --from=build /app/build ./build
COPY --from=build /app/package.json .
EXPOSE 3000
# fixed non-root UID/GID; the server writes nothing (BODY_SIZE_LIMIT/ORIGIN come from env).
# The image's ENTRYPOINT is node itself, so CMD is just the script.
USER 10001:10001
CMD ["build"]
