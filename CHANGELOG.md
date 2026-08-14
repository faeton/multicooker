# Changelog

Notable changes to multicooker. Newest first.

## Unreleased

### Added
- **Model aliases in participant specs.** `fable` / `opus` / `sonnet` /
  `haiku` may stand wherever a flavor can, expanding to flavor `claude`
  with `model:` pinned to `claude-fable-5` / `claude-opus-5` /
  `claude-sonnet-5` / `claude-haiku-4-5` — so a specific model is a
  first-class arm instead of a post-scaffold hand-edit of `brief.yaml`.
  Works in `new --participants`, `add-participant`, and `chef --chef`.
  Rename with `arm-a=opus`; use any other id with
  `x=claude:claude-opus-4-8`. Bare flavors are unchanged (`claude` still
  means "CLI default"), and aliases may not shadow flavor names. New
  `new_cook.parse_actor()` returns `(name, flavor, model)`;
  `parse_participant()` remains as a 2-tuple wrapper.
- **`multicooker models [flavor …]`.** Runs the CLI's own model-list
  command *inside* `mc-base-<flavor>` with a cred snapshot mounted
  (reusing `compose_render._auth_volumes`, so it can't drift from what
  cells get). The host CLI is a different build and can offer a
  different list — this asks the binary that will actually run. claude
  and codex have no non-interactive list, so those report the in-image
  CLI version, which is what bounds the legal ids anyway.
- **`multicooker doctor --images`.** Compares the CLI baked into each
  base image against the host's and reports image build age. Advisory
  by default (an old image still works, it just isn't what you think
  you're running); `--strict` promotes it to a failure.
- **Judge-coverage warning.** Under
  `judging.policy: require_distinct_flavor`, dropping same-flavor
  scores can thin coverage unevenly — in a lineup like
  fable/opus/sonnet + codex + grok judged by codex + agy, the claude
  arms get two scores each and the codex arm one. `brief_schema`
  now warns when any participant ends up with no judge, or when
  coverage is uneven across participants.

### Fixed
- **Base images are no longer silently stale.** `ensure_built()` only
  ever built what was *missing*, and the claude/codex/triad Dockerfiles
  install their CLIs unpinned, so an image froze at whatever version
  npm served on build day and nothing ever refreshed it. Since the CLI
  inside the image picks each cell's default model and decides which
  `model:` ids are legal, that silently downgraded cooks: on a
  two-month-old image, claude cells resolved `claude-opus-4-7` while
  the host CLI resolved Opus 5; `model: gpt-5.6-sol` exited 1 on codex
  0.133.0; and that codex client could no longer parse the server model
  catalogue at all (`unknown variant "max"`). Builds now stamp the
  image with `org.multicooker.base.recipe-sha256`, and `ensure_built()`
  rebuilds when the base Dockerfile changed — so editing one (e.g.
  bumping a pinned CLI) takes effect instead of being ignored forever.
  Upstream drift is deliberately not auto-rebuilt; `doctor --images`
  reports it and `build-base --force` acts on it. See
  `docs/pitfalls.md` #14.
- **`GROK_VERSION` bumped 0.1.220 → 1.0.3** in the grok and triad base
  images. **Breaking for pinned grok models:** the 0.1.x CLI offered
  `grok-build`/`grok-build-latest` alongside `grok-4.6`/`grok-4.5`;
  1.0.x offers only the latter pair, so a brief pinning
  `model: grok-build` will fail with `unknown model id` once the image
  is rebuilt. Note the bump only takes effect on a rebuild: an image
  built before recipe stamping isn't auto-rebuilt (by design — see
  above), so run `multicooker build-base --force grok triad`.
  `doctor --images` flags images it can't verify.
- **Bare `multicooker doctor` skipped grok.** Default flavors were
  `claude,codex,agy` even though the documented default participant set
  includes grok.
- **Docs corrected:** `docs/pitfalls.md` #13 claimed the host's
  `grok models` showed exactly what an identically-authed container
  would accept. It doesn't — the CLI version decides as much as the
  account does, and host and image versions diverge.
- **Machine-readable control-plane contract.** Every cook now writes
  `status.json` (live point-in-time snapshot, updated atomically with
  per-cell state), `events.jsonl` (append-only event log), and
  `summary.json` (canonical final result after `report`: ranking,
  per-judge breakdown, latest-round metrics, excluded self-flavor
  pairs). All written through a cross-process `fcntl.flock` +
  temp-file-rename so an external orchestrator can drive cooks without
  scraping stdout or parsing markdown. Legacy `*_RESULT.json` are now
  written atomically too. See `docs/control-plane-readiness.md`.
- **`multicooker status <task> [--json]`.** Current cook state from
  `status.json`, with a synthesized fallback for pre-contract cooks.
  Nonzero exit only for an unreadable cook dir, never for a failed
  participant.
- **`multicooker cancel <task>`.** Stops the compose project, writes a
  cancel marker, marks unfinished cells `cancelled`, and records the
  cancelled state — atomically, so a concurrently-finishing `cook`
  can't clobber it back to `sealed`. Partial outputs are preserved.
- **`multicooker resume <task> [--force]`.** Re-runs only the
  retryable cells (`rate_limited` / `timed_out` / `start_failed` /
  `non_zero_exit`) of the latest round, reusing each cell's exact
  prompt, archiving the prior attempt under
  `attempts/round-<N>/<p>/attempt-<k>/`, and merging new results over
  the prior result file so successful participants survive.
- **`multicooker tail <task> [actor]`.** Streams cell logs prefixed by
  actor, without the caller needing to know flavor-specific log
  filenames.
- **Required output validation.** Optional `outputs.required` in
  `brief.yaml` (`[{path, kind}]`, path relative to `out/`). A cell that
  exits cleanly but doesn't write a declared deliverable (or writes an
  empty/symlinked one) is recorded as `artifact_missing` instead of
  `ok`, in `status.json`, `trace.json`, the result file, and the
  `cell.exited` event — judging still proceeds, but the status is
  honest. More specific failures (`timed_out`, `rate_limited`, …) are
  never masked by this check.
- **`multicooker lint <task>` + rubric gating.** Cross-file check that
  every rubric dimension id in `brief.yaml` appears in `JUDGE_BRIEF.md`
  (and that `JUDGE_BRIEF.md` exists when a rubric + judges are defined).
  `doctor` runs it; `cook` and `refine` refuse to start if it fails, so
  a drifted rubric is caught before any container work.
- **Control-plane integration guide.** `docs/control-plane-integration.md`
  documents the full contract for an external orchestrator (Zuzoo): the
  `status.json`/`events.jsonl`/`summary.json`/`artifacts.json` schemas,
  cook/cell states (terminal + retryable), the command flow, visibility
  classes + safe publishing, namespaces, retention, and the Python API.
- **Public Python API.** `multicooker.api` (re-exported from the package
  root): `CookRequest`, `CookStatus`, `CookResult`, and
  `run_cook`/`run_judge`/`run_report`/`run_resume`/`cancel` plus
  read-only `get_status`/`get_result`/`get_artifacts`. Each `run_*`
  launches the CLI as a SUBPROCESS (no shared threads/locks with the
  caller) and reads the result back from the on-disk contract files — a
  convenience for embedding callers like a Zuzoo worker. The CLI +
  file contract remain the primary surface.
- **Compose/image namespaces.** `--namespace <ns>` (or
  `MULTICOOKER_NAMESPACE`) on `cook`/`judge`/`refine`/`resume` makes the
  compose project `mc-<ns>-<cook>` so two orchestrators can run
  same-named cooks without colliding. Project-name derivation is now a
  single `project.py` helper used everywhere; non-render commands
  (`cancel`/`clean`) read the persisted name from `compose.yaml`.
- **`multicooker prune --older-than DAYS`.** Server-style retention:
  tears down each stale cook's docker project and removes the directory
  (age from `status.json.updated_at`, falling back to result-file
  mtime). `--keep-results` preserves `summary.json` + `leaderboard.md`,
  `--dry-run` lists only, `--prune-images` reclaims dangling images +
  build cache. `clean` remains non-destructive of results.
- **`artifacts.json` manifest + `multicooker archive`.** `report` now
  writes `artifacts.json`, tagging every cook file with a visibility
  class — `public` (leaderboard, summary, participant `out/`, judge
  reviews), `operator` (logs/traces/results), `secret` (`.auth/`),
  `host_only` (judge mappings, sealed inbox, judge work dirs).
  Classification is denylist-first and unknown paths default to
  `operator`, never `public`. `multicooker artifacts <task>` rebuilds
  it on demand; `multicooker archive <task>` copies only `public` files
  (or `--include-operator`) into a shareable dir/`--format tar`,
  skipping symlinks and verifying every path stays inside the cook —
  `.auth/` and `_mapping.json` are never copied.
- **Strict judge schema.** `judging.strict_schema: true` in `brief.yaml`
  makes a judge whose `scores.json` doesn't match the canonical
  `{label: {dimensions: {dim: int}}}` shape record `malformed_schema`
  (surfaced in `status.json`, `JUDGE_RESULT.json`, `summary.json`, and
  the leaderboard) with its scores excluded from aggregation — no silent
  repair. A stale `scores_deanon.json` from a prior run is cleared at the
  start of each judge so a now-failing judge can't aggregate old scores.
- **Anti-self-judge policy.** `judging.policy` in `brief.yaml`
  (`require_distinct_flavor` | `warn` | `allow_self`, default `warn`).
  Under `require_distinct_flavor`, `report` drops same-flavor
  (judge, participant) score pairs and records them in `summary.json`.
- **Cell exit classification.** `start_failed` (compose-up failure) and
  `oom_killed` (`docker inspect .State.OOMKilled`) are now detected and
  distinguished from a plain `non_zero_exit`.

### Changed
- **Replaced the `gemini` flavor with `agy` (Google Antigravity CLI).**
  gemini-cli is being retired; `agy` is its successor. The flavor is
  renamed across the schema, CLI defaults, rate-limit patterns, metrics,
  templates, and examples — `gemini` is no longer a valid flavor. The
  base image installs the standalone agy binary
  (`curl … antigravity.google/cli/install.sh | bash`, glibc/musl,
  auto-update pinned off) instead of `npm i -g @google/gemini-cli`, and
  the entrypoint runs `agy --print … --print-timeout 3600s
  --dangerously-skip-permissions --add-dir /work`.
- **agy auth: Keychain → token-file bridge.** Unlike gemini-cli, agy
  does not read `~/.gemini/oauth_creds.json`. On macOS it stores its
  OAuth session in the login Keychain (`zalando/go-keyring`, service
  `gemini` / account `antigravity`, `go-keyring-base64:` wrapped); the
  Linux build reads a plain file
  `~/.gemini/antigravity-cli/antigravity-oauth-token`. `_snapshot_agy`
  now extracts+decodes the Keychain blob (or copies the file on a Linux
  host) into the per-cook `.auth/agy/`, so containers authenticate
  headlessly with no interactive sign-in. See `docs/auth.md`.
- **Sealed judge inbox no longer leaks identity.** `judging/_inbox/<p>/`
  now contains only the participant's `out/` plus a sanitized
  `meta.json` (`exit_class` + `round`); `PROMPT.txt`, `trace.json`,
  `usage/`, and logs — which name the flavor — are no longer copied
  into the blind judge input.
- **`report` round semantics.** `report` now reads the latest round's
  result file (`REFINE_<N>_RESULT.json` when present, else
  `RUN_RESULT.json`), so leaderboard metadata isn't stale after a
  refine, and ignores judge folders not listed in `brief.yaml`.

- **`grok` flavor.** xAI's CLI is now a first-class participant /
  judge alongside `claude` / `codex` / `gemini`. Uses
  `~/.grok/auth.json` (OAuth oidc, ~6h token), single-file RO
  bind-mount into the container, codex-style headless invocation
  (`grok -p "$PROMPT" --always-approve`). Pinned to
  `GROK_VERSION=0.1.220` in the base Dockerfile; override via
  `--build-arg`. Models: `grok-build` (default), `grok-build-latest`.
  See `docs/auth.md` for the cred layout.
