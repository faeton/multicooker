# mc-base-grok — shared base image for grok (xAI CLI) participants/judges.
# The grok installer (https://x.ai/cli/install.sh) detects the OS/arch, drops
# a static binary into $HOME/.grok/downloads/, symlinks $HOME/.grok/bin/grok,
# and tries to edit shell rc files. We invoke it non-interactively as `node`
# and put ~/.grok/bin on PATH ourselves.
#
# Pinned to GROK_VERSION for reproducibility; bump after smoke-testing a new
# release. Override at build time: --build-arg GROK_VERSION=1.0.4
#
# The pin decides which models the cell can use: `grok models` is answered by
# the CLI+account pair, so an old pin can offer a different (usually older)
# list than the host. Verify after bumping — see docs/pitfalls.md #13.
FROM node:22-slim

ARG GROK_VERSION=1.0.13

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /work /home/node/.grok \
 && chown -R node:node /work /home/node/.grok

USER node
WORKDIR /home/node
ENV HOME=/home/node

# Install script writes to $HOME/.grok/{downloads,bin} and appends to ~/.bashrc.
# The rc edit is harmless (we set PATH via ENV below) and the install dir
# stays writable for runtime session/trust files.
RUN curl -fsSL https://x.ai/cli/install.sh | bash -s "$GROK_VERSION"

ENV PATH=/home/node/.grok/bin:$PATH

WORKDIR /work
