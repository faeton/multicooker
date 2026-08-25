# mc-base-agy — shared base image for agy (Google Antigravity CLI) participants/judges.
# agy is the successor to gemini-cli; it ships as a standalone binary (not npm)
# and reuses ~/.gemini for OAuth creds. The install script auto-detects
# linux/{amd64,arm64} + glibc/musl and drops the binary in ~/.local/bin/agy.
#
# The CLI itself needs no Node, but the *cell* does: participants and judges are
# routinely asked to `npm install`, build and run a test suite inside the
# container, and a judge that cannot execute a submission falls back to grading
# the README. This image sat on debian:12-slim until 2026-08-25, which left agy
# the only flavor with no JS runtime — it could not run one line it wrote. Stay
# on the same node:22-slim base as the other flavors; the agy binary is layered
# on top of it, not instead of it.
FROM node:22-slim

# node:22-slim carries neither curl (needed by the installer below) nor git.
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git \
    && rm -rf /var/lib/apt/lists/*

# uid 1000 'node' already ships with node:22-slim and matches the compose
# mounts (/home/node) and the hardening user (1000:1000) — same convention as
# the claude base, so this image must not create its own.
RUN mkdir -p /work /home/node/.gemini \
 && chown -R node:node /work /home/node/.gemini

USER node
ENV HOME=/home/node
ENV PATH=/home/node/.local/bin:$PATH
# agy phones home for self-updates on first run; pin to the build-time version
# so cooks are reproducible and don't fetch a new binary mid-run.
ENV AGY_CLI_DISABLE_AUTO_UPDATE=1

# Install the agy binary into ~/.local/bin (no root needed). The script also
# configures shell profiles; harmless during build.
#
# NOT pinnable, unlike grok's GROK_VERSION: this installer takes only
# -d/--dir and -h, resolves "latest" from a manifest, and rejects any other
# argument. So the version here is decided by whenever the image was last
# built — check it with `multicooker doctor --images`, and re-check
# `multicooker models agy` after a rebuild, since the model list and the id
# format (label vs id) have changed across agy releases.
RUN curl -fsSL https://antigravity.google/cli/install.sh | bash

WORKDIR /work
