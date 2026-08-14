#!/bin/sh
# grok (xAI CLI) entrypoint inside the multicooker sandbox.
# Reads /work/PROMPT.txt and prints the response. --always-approve auto-
# approves tool calls (container = sandbox). If MULTICOOKER_MODEL is set,
# pass it via -m so brief.yaml can pin a model. Valid ids are the grok CLI's
# own aliases, NOT provider API ids — an id it doesn't know is rejected with
# "unknown model id" (exit 1). The alias set moves between CLI releases
# (grok-build/grok-build-latest on 0.1.x; grok-4.5/grok-4.6 on 1.0.x), so ask
# the image that will run: `multicooker models grok`. The host's `grok models`
# answers for a different binary — see docs/pitfalls.md #13.
set -e
PROMPT_FILE="/work/PROMPT.txt"
if [ ! -f "$PROMPT_FILE" ]; then
  echo "mc-entrypoint: $PROMPT_FILE not present" >&2
  exit 64
fi
PROMPT="$(cat "$PROMPT_FILE")"
if [ -n "$MULTICOOKER_MODEL" ]; then
  exec grok -p "$PROMPT" --always-approve -m "$MULTICOOKER_MODEL"
fi
exec grok -p "$PROMPT" --always-approve
