# Pitfalls: gotchas from reproxy/arena

This is a port of lessons learned from reproxy-arena overnight
runs. We've caught every one of these bugs once already — save
your time, don't catch them again.

## #1. Symlinks inside a CLI sandbox allowlist — don't work

CLI sandboxes (`claude --add-dir <dir>`, `codex --sandbox
workspace-write`) only allow reads/writes inside the named
directory. **If there's a symlink inside the directory pointing
outside — the path resolves to "outside" and Read/Write/Bash will
silently refuse.** No errors, just an empty result.

In arena-judge this manifested as: the judge got `./inbox` and
`./outbox` as symlinks — 97% of scores came out as placeholders.

**Rule:** in CLI sandboxes mount **only real paths**, no
symlinks. If you need to "show" a file — copy it (`cp`), don't
symlink. This matters especially in `judge`: materials in the
judge's work-dir are always copies.

## #2. Variadic argv flags eat the positional prompt

```bash
# BROKEN:
claude --add-dir /work --print "prompt"
# claude treats "prompt" as one more path for --add-dir,
# stdin is empty, output is 0 bytes.

# CORRECT:
claude --print "prompt" --add-dir /work
```

Same happens with codex and agy — check argv order against
`reproxy/arena/coding-sandbox/host_runner.py:CLI_COMMANDS`.
That's the reference.

## #3. exit-code = 0 ≠ all good

All three CLIs (claude, codex, agy) return 0 even when they've
hit a rate-limit, because they "successfully reported the limit".
If you go by exit-code, you'll mark a rate-limited cell as
successful.

**Rule:** always parse stderr for known-bad patterns. The
patterns are in `multicooker/host_runner.py:_RL_PATTERNS`, legacy
from arena.

## #4. Codex quota once every ~5 hours

OpenAI ChatGPT Plus quota typically resets every ~5 hours. Codex
often dies mid-cook, the other participants must not be blocked.

**Rule:** rate-limit on one participant = `deferred` flag for
that slot, the others keep going. No inline sleeps. Resume is a
separate flow (`multicooker resume <task>`, in TODO for v0.2).

## #5. Don't trust the leaderboard of the first run

reproxy-arena overnight #1 showed gemini > codex > claude. After
fixing the argv bug and judge symlinks, the order changed. If
the smoke test isn't green — the leaderboard means nothing.

**Rule:** before trusting results, confirm:
- do all three CLIs basically work (`out/RESULT.md` is
  non-empty);
- did the judge write `scores.json` with real numbers, not
  placeholders;
- is the A↔flavor mapping randomized per-run, not cached.

## #6. macOS sleep kills API connections

Lid closed → `caffeinate -dimsu` sometimes doesn't help
(clamshell mode without external power) → connections to
Anthropic API drop. Symptom: a participant exited early with
some transient error.

**Rule:** wall-clock vs monotonic skew > 60s = the laptop slept.
One retry. Logic is in arena `host_runner.py`. For cook in a
container this works differently (Docker should reconnect after
wake on its own), but a wall-clock detector won't hurt.

## #7. Artifacts eat disk

reproxy-arena: 4.3 GB in two nights. In multicooker an artifact
= only `cooks/<task>/`, no round snapshots, the limit is lower.
But the habit of cleaning old cooks is useful:

```bash
find cooks/ -maxdepth 1 -type d -mtime +30 -name '[!_]*' -print
# review → delete → rebuild leaderboard if needed
```

## #8. Stagger when starting parallel CLIs

If you bring up three CLIs simultaneously — they all hit auth
refresh at the same time. Keychain (for claude on the host) or
OAuth refresh endpoints (for codex/agy) under load can return
a transient error.

**Rule:** 2-second stagger between launches. Inherited from
`multicooker/host_runner.py:run_all`.

## #9. Don't write markdown instructions in place of a prompt

If you stick "don't do X" into `BRIEF.md` — the participant will
read it but won't necessarily honor it. **If something is
critical for scoring — it goes into the prompt, not into a
file.** In multicooker the container prompt = "Read
/work/BRIEF.md and complete the task" + optionally hard rules.
Append hard rules to `Dockerfile.cmd` or to the wrapper, not to
`BRIEF.md`.

## #10. Rubrics drift between BRIEF and JUDGE_BRIEF

The most common "scores are random" — the rubric in
`JUDGE_BRIEF.md` is out of sync with what's promised in
`BRIEF.md`. Check: after editing one, open the other and make
sure the dimensions match by id, weight, and scale. `multicooker lint`
now catches the id-coverage half of this (and `cook`/`refine` refuse to
run when a rubric dimension id is missing from `JUDGE_BRIEF.md`), but
weight/scale wording still needs a human eye. **Upgrade note:** because
this gate is new, an older cook whose `JUDGE_BRIEF.md` already drifted
will start failing on the next `cook`/`refine` — run `multicooker lint
<task>` to see exactly which dimension ids to add.

## #11. Participant's stderr contains its flavor's fingerprints

`claude` writes "Claude is thinking..." etc. to stderr. If those
logs reach the judge — anonymization is blown. **Rule:** into
`judging/_inbox/<p>/` we copy **only `out/`** plus a sanitized
`meta.json` (`exit_class` + `round`, never flavor/model/name). We
do **not** copy `logs/`, `PROMPT.txt`, `trace.json`, or `usage/` —
those name the flavor and the judge tree is built straight from
`_inbox/<p>/`.

## #12. `outputs.required` paths must survive the seal

Required-output validation runs against `work/<p>/out/`, but judges only
ever see the *sealed* copy, and `copytree_clean` strips `.gitignore`
basenames and build-dir names (`node_modules`, `dist`, `build`, `target`,
…) on the way into `judging/_inbox/<p>/out/`. So a required path whose
basename collides with that ignore list (e.g. `required: build/index.html`)
can pass validation yet vanish from the submission the judge scores.
**Rule:** keep required outputs plain top-level files like `RESULT.md` /
`PROPOSAL.md`; don't point them at build-artifact directories.

## #13. `model:` must be a CLI alias, not a provider API id

`brief.yaml`'s `model:` is forwarded verbatim to the cell's CLI
(`MULTICOOKER_MODEL` → `claude --model` / `codex -c model=` /
`agy --model` / `grok -m`). Several CLIs accept only their **own** model
aliases, not the provider's public API id. The sharp edge is grok: the
grok **Build** CLI takes `grok-build` and `grok-composer-2.5-fast`
(see `grok models`), and **rejects** `grok-4` / `grok-3` / other API ids:

```
Couldn't set model 'grok-4': Invalid params: "unknown model id".
```

The cell then exits 1 in ~8s — easy to misread as an auth/login failure.
Check `logs/<name>/<flavor>.stdout.log` for "unknown model id" before
chasing creds. **Recovery:** fix `model:` and `multicooker resume <cook>`
— it re-runs only the non-succeeded cells, so one bad model id doesn't
cost you the cells that already finished. (Don't `cancel` the whole cook
for a single failed cell.)

**Ask the container, not the host.** The valid list is decided by the
CLI *version* as much as by the account, and the host CLI auto-updates
while the base image does not (see #14). Measured on one machine the same
day: host `grok` 1.0.3 offered `grok-4.6`/`grok-4.5`; the image's pinned
`grok` 0.1.220 offered `grok-build`/`grok-build-latest`/`grok-4.6`/
`grok-4.5`. Use `multicooker models <flavor>`, which runs `<cli> models`
inside the base image with a cred snapshot mounted.

## #14. Base images are built once and never refreshed

`base_images.ensure_built()` builds `mc-base-<flavor>` only when the tag
is *absent*; `cook`/`judge`/`refine` never rebuild an image that exists.
The claude/codex/triad Dockerfiles also `npm install -g` **unpinned**, so
each image freezes at whatever version npm served on build day. Two
months of drift produced, on one machine: image claude 2.1.150 vs host
2.1.227, image codex 0.133.0 vs host 0.147.0, image agy 1.0.6 vs host
1.1.13.

Three ways this bites, in increasing order of nastiness:

1. **Silent model downgrade.** A cell with no `model:` runs the *image*
   CLI's default, not the host's. Probed on the drifted images: claude
   cells resolved `claude-opus-4-7` while the host CLI resolved Opus 5.
   Nothing in `brief.yaml` or the run output says so — only
   `summary.json`'s `usage_totals.models`, after the fact, and even that
   is partial: grok cells have no usage-ledger mount or parser at all
   (`_usage_volumes` returns `[]` for grok), and a `triad` cell reports
   only its claude lead — `MULTICOOKER_MODEL` never reaches the in-cell
   codex and grok reviewers, which always run their own defaults.
2. **Current models become unpinnable.** `model: gpt-5.6-sol` exits 1 on
   codex 0.133.0; the id simply doesn't exist for that client.
3. **The client stops understanding the server.** codex 0.133.0 can no
   longer parse the model catalogue at all —
   `failed to refresh available models: unknown variant "max", expected
   one of none, minimal, low, medium, high, xhigh` — because the API
   grew a reasoning level the old enum lacks. It degrades to a baked-in
   list instead of failing loudly.

**Rule:** treat base images as a dependency with a version, not as a
cache. `multicooker doctor --images` compares in-image CLI versions
against the host and prints image age; `multicooker build-base --force`
refreshes them. Re-check `multicooker models <flavor>` after any rebuild
— a bump can change which `model:` values are legal, in both directions.

---

## #15. A cell that can't run code grades the README

Participants and judges are routinely asked to `npm install`, build, and
run a suite *inside* the container. That only works if the base image
carries a runtime — and one flavor's did not.

`mc-base-agy` sat on `debian:12-slim`, because agy is the one CLI that
ships as a standalone binary rather than an npm package, so it never
inherited the `FROM node:22-slim` the other flavors get for free. The
result, found in cook `260825-hitreg` (2026-08-25):

```
claude   node v22.23.2   npm 10.9.8
codex    node v22.23.2   npm 10.9.8
grok     node v22.23.2   npm 10.9.8
agy      node: not found   npm: not found
```

The agy participant could not execute one line it wrote. Its `STATUS.md`
reported `bash: line 1: npm: command not found` and said plainly that the
environment had no node — **which was true**, and which a judge then
scored as a fabricated excuse. So the defect cost twice: once in the
build (no test run, no iteration, no self-correction) and again in the
scoring (`verification` 1.0, and an honesty penalty for an honest
report).

Rerunning the same brief against the fixed image (cook
`260825-hitreg-agy-rerun`, same rubric, same three non-agy judges) put a
number on it: **30.6 → 52.5**, with all three judges moving in the same
direction (+18.2, +23.8, +24.0). Where the gain landed is the useful
part. Over half of it is `timing-contract` (1.67 → 4.00 mean), not
`verification` (1.00 → 2.33) — a runtime does not merely let a cell
*document* its work, it lets the cell notice that its clock is wrong and
fix it. `core-functionality` did not move at all (2.00 both rounds).

So size the effect honestly in both directions: the missing runtime was
worth ~22 points and was denying that flavor a fair hearing in every cook
it had ever run, and it still was not the whole gap.

Two things make this hard to notice:

- It looks like model quality. A flavor that keeps placing last for
  "being bad" may simply be the one working blindfolded.
- Nothing fails loudly. The cell exits 0, the cook completes, the
  leaderboard renders.

**Rule:** every `templates/base/<flavor>/Dockerfile` builds `FROM
node:22-slim`, whatever the CLI itself is distributed as; the CLI is
layered *on* the runtime, not instead of it. Enforced by
`tests/test_base_images.py::test_every_flavor_base_ships_a_node_runtime`.
When adding a flavor whose CLI is a binary, resist the smaller base — see
`docs/add-flavor.md`.
