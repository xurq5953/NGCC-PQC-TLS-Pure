# Build only from a verified `bundle export` context, not the entire checkout.
# x86_64 is the artifact ABI. On Apple Silicon use the supplied x86 Lima VM.
FROM --platform=linux/amd64 node:24.16.0-bookworm-slim AS frontend
WORKDIR /build/web
COPY app/web/ ./
ENV CI=true VITE_SERVICE_BASE_URL=/api/v1 VITE_PQC_PAYMENT_ENABLED=true VITE_PQC_LEGACY_HISTORY_ENABLED=false
RUN npm install --global pnpm@12.8.0 \
    && pnpm install --frozen-lockfile --config.verifyDepsBeforeRun=false \
    && pnpm run build

FROM --platform=linux/amd64 ghcr.io/astral-sh/uv:0.12.22 AS uv
FROM --platform=linux/amd64 ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive UV_PYTHON_INSTALL_DIR=/opt/python UV_PROJECT_ENVIRONMENT=/opt/venv PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install --yes --no-install-recommends \
    ca-certificates redis-server iproute2 iputils-ping procps util-linux jq gcc libc6-dev libpcre2-8-0 zlib1g libstdc++6 libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && (getent passwd 1000 >/dev/null || useradd --uid 1000 --create-home ngcc)
COPY --from=uv /uv /uvx /usr/local/bin/
WORKDIR /mnt/c/Users/59531/Documents/ClionProjects/NGCC-PQC-TLS
COPY --chown=1000:1000 app/ ./
COPY manifest.json ./portable-manifest.json
COPY third-party-notices/ /opt/ngcc/third-party-notices/
COPY --chown=1000:1000 development-sources/ ./development-sources/
COPY --from=frontend /build/web/dist/ ./web/dist/
COPY --chown=1000:1000 native-cache/ /home/xurq/.cache/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c/native/
RUN uv python install 3.12.15 && uv sync --frozen --python 3.12.15 \
    && uv run --no-sync python -m deploy.portable.render_helper scripts/network_lab/helper.sh /tmp/helper.sh \
    && install -d -m 0755 /usr/local/libexec/ngcc-network-lab \
    && install -m 0755 /tmp/helper.sh /usr/local/libexec/ngcc-network-lab/helper.sh \
    && gcc -O2 -Wall -Wextra -Werror scripts/network_lab/launcher.c -o /tmp/enter \
    && install -o root -g 1000 -m 4750 /tmp/enter /usr/local/libexec/ngcc-network-lab/enter \
    && install -d -o 1000 -g 1000 -m 0700 /home/xurq /home/xurq/.local /home/xurq/.local/state /home/xurq/.local/state/ngcc-pqfin /home/xurq/.local/state/ngcc-pqfin/75254d37-4d73-4381-a770-e906c23fa76c \
    && rm -f /tmp/helper.sh /tmp/enter
COPY entrypoint.sh /usr/local/bin/ngcc-entrypoint
RUN chmod 0755 /usr/local/bin/ngcc-entrypoint
ENV HOME=/home/xurq PATH=/opt/venv/bin:/usr/local/bin:/usr/bin:/bin
EXPOSE 19528
HEALTHCHECK --interval=10s --start-period=900s --timeout=3s --retries=6 CMD ["/opt/venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:19528/', timeout=2)"]
ENTRYPOINT ["/usr/local/bin/ngcc-entrypoint"]
