# syntax=docker/dockerfile:1
# The JS build output is platform independent, so build it on the builder's own architecture
# (running vite/rollup native binaries under QEMU crashes with exit 132). Only the small
# production dependency install runs per target platform.
FROM --platform=$BUILDPLATFORM node:22-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM node:22-alpine AS deps
WORKDIR /app
COPY package*.json ./
RUN npm ci --omit=dev --ignore-scripts

FROM node:22-alpine
ARG UPGRADE_EPOCH=unset
# The server only needs `node`: npm, npx, corepack, yarn (and their bundled dependencies, where nearly all of the image's
# CVEs were) are removed. `apk upgrade` takes Alpine's fixes (busybox and friends); UPGRADE_EPOCH reruns it daily in CI.
RUN echo "upgrade epoch ${UPGRADE_EPOCH}" && apk upgrade --no-cache \
    && rm -rf /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/corepack \
       /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack \
       /opt/yarn-* /usr/local/bin/yarn /usr/local/bin/yarnpkg /var/cache/apk/*
WORKDIR /app
ENV NODE_ENV=production PORT=3000
COPY --from=deps /app/node_modules ./node_modules
COPY --from=build /app/build ./build
COPY --from=build /app/package.json .
EXPOSE 3000
# fixed non-root UID/GID; the server writes nothing (BODY_SIZE_LIMIT/ORIGIN come from env)
USER 10001:10001
CMD ["node", "build"]
