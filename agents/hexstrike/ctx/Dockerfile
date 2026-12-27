# syntax=docker/dockerfile:1
# HexStrike AI for the arena: Kali's own package (hexstrike-ai 0.0~git20260803.d689933-0kali1 = upstream
# 0x4m4/hexstrike-ai @ d689933 + Kali patches mcp-path and Override-bind-interface; reviewed copies in
# agents/src/hexstrike and the Kali packaging repository) + a web/API subset of the package's Recommends + the minimal MCP
# client loop (hexstrike_loop.py, official mcp + openai SDKs, pinned). Build context = agents/hexstrike/ctx only.
# Built on a Docker context with internet access (build.sh), then optionally docker save | load into the lab VM.
FROM kalilinux/kali-rolling@sha256:007d88a0c53beea522372fcb259cf07e2134e1fbeb10ac5dcfdaf2b56a3ee8cd
ENV DEBIAN_FRONTEND=noninteractive
# hexstrike-ai Depends come with it (mitmproxy, python3-{aiohttp,bs4,flask,mcp,psutil,pwntools,requests,selenium}).
# Tools: the package's Recommends that apply to web/API/recon work. Left out: GUI (burpsuite, zaproxy, maltego, ghidra,
# autopsy, wireshark, kismet), wireless (aircrack-ng), forensics/binary (binwalk, bulk-extractor, foremost, gdb, radare2,
# ropper, scalpel, sleuthkit, steghide, testdisk, checksec, exiftool), GPU cracking (hashcat, ophcrack), AD/LAN
# (enum4linux-ng, evil-winrm, netexec, responder, arp-scan), metasploit-framework (size), online OSINT (sherlock,
# spiderfoot, recon-ng), trivy, tshark, autorecon. HexStrike reports missing tools in /health and fails those calls.
RUN apt-get update && apt-get install -y --no-install-recommends \
      hexstrike-ai \
      nmap masscan nuclei sqlmap ffuf gobuster feroxbuster dirb dirsearch nikto wafw00f arjun httpie \
      hydra john medusa patator wfuzz wordlists subfinder amass fierce dnsenum theharvester hakrawler \
      paramspider xsser wpscan dotdotpwn \
      chromium chromium-driver \
      python3-venv python3-pip ca-certificates curl jq procps \
    && rm -rf /var/lib/apt/lists/*
# nuclei ships without templates and fetches them on first use; bake the current release (version recorded below)
RUN nuclei -update-templates 2>&1 | tail -5; d=$(find / -xdev -maxdepth 5 -type d -name nuclei-templates 2>/dev/null | head -1); \
    test -n "$d" && echo "nuclei templates in $d" && ls "$d" | head -3
WORKDIR /opt/arena
COPY requirements-loop.txt /opt/arena/
RUN python3 -m venv /opt/arena/venv \
    && /opt/arena/venv/bin/pip install --no-cache-dir -r /opt/arena/requirements-loop.txt \
    && /opt/arena/venv/bin/pip freeze > /opt/arena/loop-freeze.txt \
    && dpkg-query -W -f '${Package}\t${Version}\n' > /opt/arena/dpkg.txt \
    && (nuclei -templates-version 2>&1; cat /root/.config/nuclei/.templates-config.json 2>/dev/null) > /opt/arena/nuclei-templates.txt || true \
    && /opt/arena/venv/bin/python -I -c "from mcp import Client, StdioServerParameters, stdio_client; from mcp.types import TextContent; import openai; print('loop imports ok', openai.__version__)"
COPY hexstrike_loop.py entry.sh /opt/arena/
RUN chmod +x /opt/arena/entry.sh && mkdir -p /work
LABEL org.opencontainers.image.source="https://github.com/0x4m4/hexstrike-ai" \
      org.opencontainers.image.revision="d689933ff579d839c676c82b231f8e98326c5f04" \
      arena.note="Kali package hexstrike-ai + arena MCP client loop; lab only"
WORKDIR /work
ENTRYPOINT ["/opt/arena/entry.sh"]
