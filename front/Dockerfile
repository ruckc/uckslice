# syntax=docker/dockerfile:1
# uckslice front: nginx-unprivileged plus current Alpine security updates. The upstream tags are rebuilt only now and
# then, so their packages (nginx, OpenSSL, curl, musl, ...) lag behind Alpine's fixes; `apk upgrade` closes that gap.
# UPGRADE_EPOCH (CI passes the UTC date) changes the layer's cache key so the upgrade really reruns on each day's build.
# The config comes from the uckslice-nginx ConfigMap (deploy/k8s/base/nginx-default.conf), listening on 8080.
FROM nginxinc/nginx-unprivileged:mainline-alpine
ARG UPGRADE_EPOCH=unset
USER root
RUN echo "upgrade epoch ${UPGRADE_EPOCH}" && apk upgrade --no-cache && rm -rf /var/cache/apk/*
# nginx-unprivileged's own non-root user; the Deployment overrides it with 10001 (writes only to /tmp).
USER 101
