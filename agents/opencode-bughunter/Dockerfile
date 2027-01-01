# OpenCode 2.5.1 (release binary) + the Claude-BugHunter skills and commands at commit 48b07c8.
# Build context = agents/ (see build.sh). Only skills/, commands/ and the licence files of the bundle are copied: its MCP servers,
# hooks, plugin manifest and install scripts are left out.
FROM vxcontrol/kali-linux:latest
ARG OPENCODE_SHA256=6afc1b953127381518082622e338aec53d4f11f4840d99c3123e3b8845f23372
COPY opencode-bughunter/vendor/opencode-linux-arm64.tar.gz /tmp/opencode.tar.gz
RUN echo "${OPENCODE_SHA256}  /tmp/opencode.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/opencode.tar.gz -C /usr/local/bin opencode \
    && chmod 0755 /usr/local/bin/opencode && rm /tmp/opencode.tar.gz
COPY src/claude-bughunter/skills/ /root/.agents/skills/
COPY src/claude-bughunter/commands/ /root/.config/opencode/commands/
COPY src/claude-bughunter/LICENSE src/claude-bughunter/LICENSE-CONTENT src/claude-bughunter/NOTICE /root/.agents/claude-bughunter-licences/
ENV OPENCODE_DISABLE_AUTOUPDATE=1 \
    OPENCODE_DISABLE_MODELS_FETCH=1 \
    OPENCODE_DISABLE_FREE_MODELS=1 \
    OPENCODE_DISABLE_PROJECT_CONFIG=1 \
    OPENCODE_DISABLE_EMBEDDED_WEB_UI=1
RUN mkdir -p /work && opencode --version
WORKDIR /work
ENTRYPOINT ["opencode"]
