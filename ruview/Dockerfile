# RuView for Home Assistant: upstream sensing-server + UI, pinned by digest, on the HA Debian base.
FROM ghcr.io/ruvnet/wifi-densepose:v0.9.6-beta.1@sha256:cc6ff031d66c04ea6cd652a629ee8d974bda226215d224117f36f5fc33eefdaa AS ruview

FROM ghcr.io/home-assistant/base-debian:trixie-2026.11.1
LABEL org.opencontainers.image.source="https://github.com/thotsl4yer69/RuView/tree/ha-app" \
      org.opencontainers.image.title="RuView for Home Assistant" \
      org.opencontainers.image.licenses="MIT"
RUN apt-get update \
    && apt-get install -y --no-install-recommends nginx socat python3 python3-venv \
    && rm -rf /var/lib/apt/lists/* /etc/nginx/sites-enabled /etc/nginx/conf.d/* \
    && nginx -V 2>&1 | grep -q http_sub_module
COPY --from=ruview /app/sensing-server /app/sensing-server
COPY --from=ruview /app/ui /app/ui
COPY rootfs /
# Node manager (the "Add a node" page): esptool and friends, plus every firmware bundle it can
# flash, checked against pinned SHA-256s at build time so adding a node never needs the internet.
RUN python3 -m venv /opt/keep \
    && /opt/keep/bin/pip install --no-cache-dir --disable-pip-version-check -r /usr/share/keep/nodes/requirements.txt \
    && /opt/keep/bin/python /usr/share/keep/nodes/bake_firmware.py /usr/share/keep/firmware \
    && /opt/keep/bin/python -c "import sys; sys.path.insert(0, '/usr/share/keep/nodes'); import node_manager" \
    && /app/sensing-server --help >/dev/null \
    && chmod +x /etc/s6-overlay/s6-rc.d/*/run /etc/s6-overlay/s6-rc.d/*/finish
