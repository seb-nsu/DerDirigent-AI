# Image for isolated executors of the Dirigent (DI-37).
#
# Build:    docker build -t dirigent-executor:1 -f docker/Dockerfile .
# Envelope: "isolation": {"kind": "docker", "image": "dirigent-executor:1"}
#
# Contains Claude Code, Python and Node for the check commands. The Dirigent mounts
# only the worktree as /work and sets HOME to a throwaway /tmp/home.
# Sign-in in the container only through environment variables (ANTHROPIC_API_KEY or
# CLAUDE_CODE_OAUTH_TOKEN from `claude setup-token`), never through mounted
# folders of the machine. After the first build, pin the version from `claude --version`
# below so a run stays traceable; when raising it, change the version here and in the image name.
FROM node:22-bookworm-slim

ARG CLAUDE_CODE_VERSION=latest

RUN apt-get update \
 && apt-get install -y --no-install-recommends git python3 python3-pip python3-venv ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && npm install -g "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" \
 && npm cache clean --force \
 && git config --system --add safe.directory '*'

# No root at run time; on Linux the Dirigent also sets --user.
USER node
WORKDIR /work
ENV HOME=/tmp/home \
    PYTHONDONTWRITEBYTECODE=1 \
    DISABLE_AUTOUPDATER=1
