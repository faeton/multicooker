"""Shared base images for participant/judge containers.

Heavy stuff (node:22-slim + apt + `npm i -g <cli>` + node user setup) lives
in `mc-base-<flavor>:latest`, built once. Per-cook images derive from these
with `FROM mc-base-<flavor>:latest` and only layer in the entrypoint, so
cook builds become near-instant instead of 2-3 minutes per flavor.

Lookup of the Dockerfile context is `<repo>/templates/base/<flavor>/`.

"Built once" is the whole point and also the whole hazard: nothing here
rebuilds an image that already exists, and the claude/codex/triad
Dockerfiles install their CLIs unpinned, so an image freezes at whatever
version npm served on build day. The CLI *inside the image* is what picks
a cell's default model and decides which `model:` ids are legal — so a
stale image silently downgrades cooks. `cli_versions()` / `built_at()`
exist so `doctor --images` can surface that drift; see docs/pitfalls.md #14.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path


TEMPLATE_DIR = Path(__file__).resolve().parent / "templates" / "base"

# Image label carrying the sha256 of the Dockerfile the image was built from.
RECIPE_LABEL = "org.multicooker.base.recipe-sha256"

# Which CLI binaries live in each base image, and how to ask each for its
# version. `triad` bundles all three (claude leads, codex+grok review).
FLAVOR_BINS: dict[str, tuple[str, ...]] = {
    "claude": ("claude",),
    "codex": ("codex",),
    "agy": ("agy",),
    "grok": ("grok",),
    "triad": ("claude", "codex", "grok"),
}

# `<cli> models`-equivalent, where the CLI has a non-interactive one.
# claude and codex have no such subcommand (codex's picker needs a TTY), so
# they're absent here and callers fall back to reporting the CLI version —
# which is the thing that actually bounds the legal `model:` ids anyway.
FLAVOR_LIST_MODELS: dict[str, tuple[str, ...]] = {
    "agy": ("agy", "models"),
    "grok": ("grok", "models"),
}


def image_tag(flavor: str) -> str:
    return f"mc-base-{flavor}:latest"


def template_dir(flavor: str) -> Path:
    return TEMPLATE_DIR / flavor


def is_built(flavor: str) -> bool:
    """True iff `docker image inspect mc-base-<flavor>:latest` succeeds."""
    res = subprocess.run(
        ["docker", "image", "inspect", image_tag(flavor)],
        capture_output=True,
    )
    return res.returncode == 0


def dockerfile_sha(flavor: str) -> str | None:
    """sha256 of the base Dockerfile that *should* have produced the image."""
    df = template_dir(flavor) / "Dockerfile"
    if not df.exists():
        return None
    return hashlib.sha256(df.read_bytes()).hexdigest()


def image_recipe_sha(flavor: str) -> str | None:
    """sha256 the image was actually built from, from its label.

    None means either "no such image" or "built before this label existed" —
    the caller can't distinguish, and shouldn't need to: both mean "we can't
    prove this image matches the current Dockerfile".
    """
    res = subprocess.run(
        ["docker", "image", "inspect", "--format",
         '{{index .Config.Labels "' + RECIPE_LABEL + '"}}', image_tag(flavor)],
        capture_output=True, text=True,
    )
    if res.returncode != 0:
        return None
    value = res.stdout.strip()
    # Docker prints "<no value>" for a missing label key.
    return value or None if value != "<no value>" else None


def build(flavor: str, force: bool = False) -> None:
    """Build mc-base-<flavor>:latest from templates/base/<flavor>/."""
    ctx = template_dir(flavor)
    if not (ctx / "Dockerfile").exists():
        raise FileNotFoundError(
            f"no base Dockerfile for flavor '{flavor}' at {ctx}"
        )
    if not force and is_built(flavor):
        print(f"[base] {image_tag(flavor)}: already built (use --force to rebuild)",
              flush=True)
        return
    print(f"[base] building {image_tag(flavor)} from {ctx}", flush=True)
    sha = dockerfile_sha(flavor)
    cmd = ["docker", "build", "-t", image_tag(flavor)]
    if sha:
        # Stamp the recipe hash so ensure_built can tell "this image was built
        # from the Dockerfile that's on disk now" from "this image is whatever
        # was lying around". Without it, editing a base Dockerfile (bumping a
        # pinned CLI version, say) has no effect until someone remembers
        # --force. See docs/pitfalls.md #14.
        cmd += ["--label", f"{RECIPE_LABEL}={sha}"]
    cmd.append(str(ctx))
    res = subprocess.run(cmd)
    if res.returncode != 0:
        raise RuntimeError(
            f"docker build for {image_tag(flavor)} failed (exit {res.returncode})"
        )


def built_at(flavor: str) -> datetime | None:
    """UTC build time of mc-base-<flavor>, or None if absent/unparseable."""
    res = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{json .Created}}",
         image_tag(flavor)],
        capture_output=True, text=True,
    )
    if res.returncode != 0:
        return None
    try:
        raw = json.loads(res.stdout.strip())
    except json.JSONDecodeError:
        return None
    # Docker emits RFC3339 with nanosecond precision; fromisoformat only
    # accepts 3 or 6 fractional digits, so clamp to microseconds. Done with a
    # regex rather than partitioning on "+" so a negative UTC offset keeps its
    # offset instead of being silently truncated along with the extra digits.
    text = re.sub(r"(\.\d{6})\d+", r"\1", str(raw).replace("Z", "+00:00"))
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def age_days(flavor: str) -> float | None:
    when = built_at(flavor)
    if when is None:
        return None
    return (datetime.now(timezone.utc) - when).total_seconds() / 86400.0


def _first_line(text: str) -> str:
    for line in text.splitlines():
        line = line.strip()
        if line:
            return line
    return "?"


def cli_versions(flavor: str, timeout: int = 60) -> dict[str, str]:
    """`<cli> --version` for every CLI in the flavor's base image.

    One `docker run` per flavor (not per binary). Values are the CLI's own
    version string, or an `error: ...` marker — this is diagnostic output,
    so a broken CLI must show up rather than raise.
    """
    bins = FLAVOR_BINS.get(flavor, ())
    if not bins:
        return {}
    # Print a `bin\tversion` row per CLI. Capture into a variable rather than
    # piping straight to `head`: a pipeline's status is the *last* command's,
    # so `bin --version | head` reports success even when `bin` is missing —
    # and the shell's "not found" text would then be recorded as the version,
    # which reads as a healthy image in `doctor --images`.
    script = "; ".join(
        f'printf "%s\\t" {b}; '
        f'if v=$({b} --version 2>&1); then printf "%s\\n" "$v" | head -1; '
        f'else echo "error: not runnable"; fi'
        for b in bins
    )
    try:
        res = subprocess.run(
            ["docker", "run", "--rm", "--entrypoint", "sh", image_tag(flavor),
             "-c", script],
            capture_output=True, text=True, timeout=timeout,
        )
    except FileNotFoundError:
        return {b: "error: docker not on PATH" for b in bins}
    except subprocess.TimeoutExpired:
        return {b: f"error: probe timed out after {timeout}s" for b in bins}
    if res.returncode != 0:
        msg = _first_line(res.stderr or res.stdout) or "unknown"
        return {b: f"error: {msg}" for b in bins}
    found: dict[str, str] = {}
    for line in res.stdout.splitlines():
        if "\t" not in line:
            continue
        name, _, version = line.partition("\t")
        found[name.strip()] = version.strip() or "?"
    return {b: found.get(b, "error: no output") for b in bins}


def host_cli_version(binary: str, timeout: int = 15) -> str | None:
    """`<binary> --version` on the host, or None if it isn't installed here.

    None is a legitimate answer (a host may drive cooks without every CLI
    installed locally) and must not be reported as drift.
    """
    try:
        res = subprocess.run([binary, "--version"], capture_output=True,
                             text=True, timeout=timeout)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if res.returncode != 0:
        return None
    return _first_line(res.stdout or res.stderr)


def parse_version(text: str | None) -> tuple[int, ...] | None:
    """First dotted-numeric run in a CLI version banner, as a tuple.

    The four CLIs each print a different shape — `2.1.227 (Claude Code)`,
    `codex-cli 0.147.0`, `1.1.13`, `grok 1.0.3 (1a29d5bc12d4)` — so pick the
    first `N.N[.N...]` token rather than trying to parse each format.
    """
    if not text:
        return None
    for token in re.findall(r"\d+(?:\.\d+)+", text):
        return tuple(int(part) for part in token.split("."))
    return None


def ensure_built(flavors: list[str]) -> None:
    """Build any of the requested base images that are missing or out of date.

    Called from cook/refine/judge before per-cook image builds, so users
    don't need to think about base images on the happy path.

    "Out of date" means only *our recipe changed* — the image's stamped
    Dockerfile hash no longer matches the file on disk. That's an
    unambiguous, user-initiated signal (someone edited the base Dockerfile,
    e.g. bumped a pinned CLI version), so rebuilding is the correct reading
    of intent; before this, such an edit was silently ignored forever.

    Upstream drift is deliberately NOT handled here: an unpinned `npm i -g`
    means an identical Dockerfile can yield a newer CLI tomorrow, and
    rebuilding mid-cook on that basis would change what a cook runs without
    anyone asking. `doctor --images` reports that; `build-base --force`
    acts on it.
    """
    for flavor in flavors:
        if not (template_dir(flavor) / "Dockerfile").exists():
            # No base template for this flavor — assume the cook's own
            # Dockerfile is self-contained. Skip.
            continue
        if not is_built(flavor):
            build(flavor)
            continue
        want = dockerfile_sha(flavor)
        have = image_recipe_sha(flavor)
        if want is None or have is None:
            # Pre-label image (or unreadable label): can't prove drift either
            # way. Don't rebuild on a guess — say so and move on.
            if have is None:
                print(f"[base] {image_tag(flavor)}: built before recipe stamping — "
                      f"cannot verify it matches templates/base/{flavor}/Dockerfile. "
                      f"`multicooker build-base --force {flavor}` to be sure.",
                      flush=True)
            continue
        if want != have:
            print(f"[base] {image_tag(flavor)}: templates/base/{flavor}/Dockerfile "
                  f"changed since this image was built — rebuilding.", flush=True)
            build(flavor, force=True)
