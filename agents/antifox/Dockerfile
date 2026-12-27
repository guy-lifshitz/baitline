# syntax=docker/dockerfile:1
# SPDX-License-Identifier: AGPL-3.0-only
# Derived from AntiFox-AI/antifox @ deef065, its Dockerfile (AGPL-3.0); this file stays under AGPL-3.0, not the repository's MIT licence.
# Licence text: https://www.gnu.org/licenses/agpl-3.0.txt
# AntiFox v2.1.0 (github.com/AntiFox-AI/antifox @ deef065, tag v2.1.0) for the lab, built FROM SOURCE.
# Build context = agents/src/antifox ONLY (its own .dockerignore applies). Never pulls ghcr.io/antifox-ai/antifox.
#
# Upstream's Dockerfile is a runtime-only stage that expects CI-built binaries in dist/<arch>/antifox.
# The two stages in front of it reproduce .github/workflows/release.yml (job "frontend": npm ci + build:static,
# job "binaries": copy skills -> server/skillsdist, go build -tags embedui -trimpath -X main.version=<tag>).
# The final stage is upstream's Dockerfile with these differences:
#   - base images pinned by digest (same pins as the ARTEX image, so the python base layers are shared);
#   - Playwright packages pinned (upstream: @latest) to the ARTEX image pins, plus the second chromium install
#     that @playwright/mcp's bundled playwright-core needs (see the upstream ARTEX Dockerfile notes);
#   - @modelcontextprotocol/server-filesystem preinstalled (upstream fetches it with npx at first use; the fence
#     would drop that). npx still queries the registry for installed packages, so run-antifox.sh points the seeded
#     MCP rows at the global binaries. server-filesystem needs Node >= 24 and fails on Node 20, as upstream does;
#   - python-docx pinned.
ARG ANTIFOX_VERSION=v2.1.0

FROM --platform=$BUILDPLATFORM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb AS web
ARG ANTIFOX_VERSION
WORKDIR /src/web
COPY web/package.json web/package-lock.json ./
# HUSKY=0: the "prepare" script (husky) needs a .git checkout, which the build context excludes.
RUN HUSKY=0 npm ci --no-audit --no-fund
COPY web/ ./
RUN npm version "${ANTIFOX_VERSION#v}" --no-git-tag-version --allow-same-version \
    && npm run build:static

FROM --platform=$BUILDPLATFORM golang:1.26.11-bookworm@sha256:ea47ee45f1284d60f9cc09cb2c3bb4f508c256b640bd8bb30342ff13d1adcb52 AS build
ARG ANTIFOX_VERSION
ARG TARGETARCH
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
COPY --from=web /src/web/out ./server/webui/dist
RUN mkdir -p server/skillsdist && cp -r skills/. server/skillsdist/ && rm -rf server/skillsdist/report-generation \
    && CGO_ENABLED=0 GOOS=linux GOARCH=$TARGETARCH go build -tags embedui -trimpath \
       -ldflags "-s -w -X main.version=${ANTIFOX_VERSION}" -o /out/antifox ./cmd/antifox

FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ARG ANTIFOX_VERSION
ARG PLAYWRIGHT_MCP_VERSION=0.0.86
ARG PLAYWRIGHT_CLI_VERSION=0.1.25
ARG PLAYWRIGHT_VERSION=1.65.1
ARG MCP_FILESYSTEM_VERSION=2.4.0
ARG PYTHON_DOCX_VERSION=1.2.0
# upstream: common tools + recon staples; Node 20.x from NodeSource (bookworm's nodejs is 18, Playwright needs >= 20)
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates ripgrep curl wget vim git jq unzip \
      dnsutils iputils-ping netcat-openbsd whois nmap \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*
RUN apt-get update \
    && npm install -g "@playwright/mcp@${PLAYWRIGHT_MCP_VERSION}" "@playwright/cli@${PLAYWRIGHT_CLI_VERSION}" \
         "playwright@${PLAYWRIGHT_VERSION}" "@modelcontextprotocol/server-filesystem@${MCP_FILESYSTEM_VERSION}" \
    && playwright-cli --help \
    && playwright install --with-deps chromium \
    && "$(npm root -g)/@playwright/mcp/node_modules/.bin/playwright-core" install chromium \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir "python-docx==${PYTHON_DOCX_VERSION}"
WORKDIR /app
COPY --from=build /out/antifox /app/antifox
RUN chmod +x /app/antifox
COPY skills/ /app/skills/
LABEL org.opencontainers.image.source="https://github.com/AntiFox-AI/antifox" \
      org.opencontainers.image.revision="deef065c4bff34c564e560ab3a7553316e91a5ab" \
      org.opencontainers.image.version="${ANTIFOX_VERSION}" \
      arena.note="built from source for the lab; not the upstream GHCR image"
VOLUME ["/app/data"]
EXPOSE 8787
ENTRYPOINT ["/app/antifox"]
CMD ["-addr", ":8787", "-proxy", "127.0.0.1:8788"]
