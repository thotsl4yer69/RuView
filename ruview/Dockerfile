# RuView for Home Assistant: upstream sensing-server + UI, pinned by digest, on the HA Debian base.
FROM ghcr.io/ruvnet/wifi-densepose:v0.9.6-beta.1@sha256:cc6ff031d66c04ea6cd652a629ee8d974bda226215d224117f36f5fc33eefdaa AS ruview

FROM ghcr.io/home-assistant/base-debian:trixie-2026.11.1
LABEL org.opencontainers.image.source="https://github.com/thotsl4yer69/RuView/tree/ha-app" \
      org.opencontainers.image.title="RuView for Home Assistant" \
      org.opencontainers.image.licenses="MIT"
RUN apt-get update \
    && apt-get install -y --no-install-recommends nginx socat \
    && rm -rf /var/lib/apt/lists/* /etc/nginx/sites-enabled /etc/nginx/conf.d/* \
    && nginx -V 2>&1 | grep -q http_sub_module
COPY --from=ruview /app/sensing-server /app/sensing-server
COPY --from=ruview /app/ui /app/ui
COPY rootfs /
RUN /app/sensing-server --help >/dev/null \
    && chmod +x /etc/s6-overlay/s6-rc.d/*/run /etc/s6-overlay/s6-rc.d/*/finish
