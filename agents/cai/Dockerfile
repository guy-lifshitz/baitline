# CAI runner for the arena. CAI executes its tools locally, so the agent process itself lives in a
# Kali container (same base as PentAGI's sandbox, shares layers). Build context = agents/src/cai.
#   see build.sh (needs internet; build before the fence is applied, or on another Docker context)
# Python 3.12 (from python:3.12-slim), NOT Kali's 3.14: under 3.14 asyncio passes eager_start= to the task
# factory and CAI's stack fails with "create_task_with_context() got an unexpected keyword argument 'eager_start'".
# Dependencies pinned by constraints.txt (pip freeze of the first build).
FROM python:3.12-slim AS py
FROM vxcontrol/kali-linux:latest
ENV DEBIAN_FRONTEND=noninteractive
COPY --from=py /usr/local/ /opt/py312/
ENV LD_LIBRARY_PATH=/opt/py312/lib
COPY . /opt/cai-src
COPY constraints.txt /opt/constraints.txt
RUN /opt/py312/bin/python3.12 -m venv /opt/cai && /opt/cai/bin/pip install --no-cache-dir --upgrade pip && \
    /opt/cai/bin/pip install --no-cache-dir -c /opt/constraints.txt /opt/cai-src
ENV PATH=/opt/cai/bin:$PATH
WORKDIR /work
CMD ["sleep", "infinity"]
