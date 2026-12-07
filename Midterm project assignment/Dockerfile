# The harness in a container: one process (worker + scheduler + dashboard).
# The Claude Agent SDK ships its own Claude Code binary, so Python is enough.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m agent
WORKDIR /app
COPY pyproject.toml README.md ./
COPY aoh ./aoh
RUN pip install --no-cache-dir '.[claude]'
# AOH_HOME holds the database, run logs and the agent's workspace: mount it as a volume.
ENV AOH_HOME=/data PYTHONUNBUFFERED=1
RUN mkdir -p /data && chown agent /data
USER agent
EXPOSE 8765
CMD ["aoh", "run"]
