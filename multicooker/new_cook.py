"""`multicooker new <name>` — scaffold a new cook folder from templates/."""

from __future__ import annotations

import re
import shutil
from datetime import date
from pathlib import Path

import yaml


TEMPLATE_DIR = Path(__file__).resolve().parent / "templates" / "cook"

_DATE_PREFIX_RE = re.compile(r"^\d{6}-")


# Model aliases: a shorthand that expands to (flavor, model) so a specific
# model is a first-class participant you can drop into any cook, rather than
# a hand-edit of brief.yaml after scaffolding. Pinning like this is also the
# only way a cook stays honest about what ran — a bare flavor takes whatever
# default the CLI inside the base image resolves that day (docs/pitfalls.md #14).
#
# Keys must not collide with flavor names (`claude`, `codex`, …): a bare
# flavor keeps meaning "this flavor, CLI default".
MODEL_ALIASES: dict[str, tuple[str, str]] = {
    "fable": ("claude", "claude-fable-5"),
    "opus": ("claude", "claude-opus-5"),
    "sonnet": ("claude", "claude-sonnet-5"),
    "haiku": ("claude", "claude-haiku-4-5"),
}


def parse_actor(spec: str) -> tuple[str, str, str | None]:
    """Parse a participant/judge spec into (name, flavor, model|None).

    Grammar, in order of precedence:

      claude                   → ("claude", "claude", None)     real flavor
      opus                     → ("opus", "claude", "claude-opus-5")  alias
      claude-a=claude          → ("claude-a", "claude", None)
      a=opus                   → ("a", "claude", "claude-opus-5")
      a=claude:claude-opus-4-8 → ("a", "claude", "claude-opus-4-8")
      claude:claude-opus-4-8   → ("claude", "claude", "claude-opus-4-8")

    An existing flavor template always wins, so adding
    `participants/opus/` makes `opus` mean that flavor again and a flavor
    whose name contains a colon keeps parsing as a flavor. In the bare
    `FLAVOR:MODEL` form the name comes from the flavor, not the whole
    spec — otherwise the participant (and its `work/` dir) would be named
    `claude:claude-opus-4-8`.

    The `FLAVOR:MODEL` form is the escape hatch for any id an alias doesn't
    cover — it's passed through verbatim, so check it against
    `multicooker models <flavor>` first.
    """
    spec = spec.strip()
    if "=" in spec:
        name, rhs = spec.split("=", 1)
        name, rhs = name.strip(), rhs.strip()
        if not name or not rhs:
            raise ValueError(f"bad participant spec '{spec}': use NAME=FLAVOR")
    else:
        name = rhs = spec

    # A real flavor always wins over this grammar. Without this, adding
    # templates/cook/participants/opus/ would silently keep resolving to
    # claude+claude-opus-5, and any pre-existing flavor whose name contains a
    # colon would start parsing as FLAVOR:MODEL.
    if _flavor_template_exists(rhs):
        return name, rhs, None

    if ":" in rhs:
        flavor, model = rhs.split(":", 1)
        flavor, model = flavor.strip(), model.strip()
        if not flavor or not model:
            raise ValueError(
                f"bad participant spec '{spec}': use NAME=FLAVOR:MODEL")
        # In the bare form the name defaults to the whole spec, which would
        # make a participant literally named "claude:claude-opus-5" (and a
        # work/ dir to match). Fall back to the flavor instead.
        if name == spec:
            name = flavor
        return name, flavor, model

    if rhs in MODEL_ALIASES:
        flavor, model = MODEL_ALIASES[rhs]
        return name, flavor, model
    return name, rhs, None


def parse_participant(spec: str) -> tuple[str, str]:
    """(name, flavor) view of `parse_actor`.

    Only for callers that genuinely don't need the model — it *discards* an
    alias's pin, so anything that renders a `model:` should call `parse_actor`.
    """
    name, flavor, _model = parse_actor(spec)
    return name, flavor


def _flavor_template_exists(flavor: str) -> bool:
    return (TEMPLATE_DIR / "participants" / flavor / "Dockerfile").exists()


def new_cook(name: str, root: Path, participants: list[str]) -> int:
    if not TEMPLATE_DIR.exists():
        print(f"error: template dir not found at {TEMPLATE_DIR}", flush=True)
        return 2
    if not _DATE_PREFIX_RE.match(name):
        name = f"{date.today():%y%m%d}-{name}"
    target = root / name
    if target.exists():
        print(f"error: {target} already exists; pick another name", flush=True)
        return 2

    parsed: list[tuple[str, str, str | None]] = []
    for spec in participants:
        try:
            parsed.append(parse_actor(spec))
        except ValueError as e:
            print(f"error: {e}", flush=True)
            return 2

    # Warn if a flavor has no Dockerfile in templates — the cook will fail at
    # build time. We still allow it: user might add the Dockerfile manually
    # after `new`, or shape templates differently. Just be loud.
    seen_flavors = {f for _, f, _ in parsed}
    missing = [f for f in seen_flavors if not _flavor_template_exists(f)]
    if missing:
        print(f"warn: no Dockerfile template for flavor(s): {missing}", flush=True)
        print("      add templates/cook/participants/<flavor>/{Dockerfile,entrypoint.sh} "
              "before running cook.")

    # Disallow duplicate participant names (flavors can repeat).
    names = [n for n, _, _ in parsed]
    if len(set(names)) != len(names):
        print(f"error: duplicate participant name in {names}", flush=True)
        return 2

    root.mkdir(parents=True, exist_ok=True)
    # Skip pseudo-flavors that are template scaffolding, not real participants
    # (e.g. _custom/, kept in templates as docs/example for new flavors).
    shutil.copytree(
        TEMPLATE_DIR, target,
        ignore=shutil.ignore_patterns("_*"),
    )

    brief_yaml = target / "brief.yaml"
    cfg = yaml.safe_load(brief_yaml.read_text())
    cfg["participants"] = [
        {"name": n, "flavor": f} | ({"model": m} if m else {})
        for n, f, m in parsed
    ]
    cfg["name"] = name
    brief_yaml.write_text(yaml.safe_dump(cfg, sort_keys=False))

    # Pre-create participant work folders.
    for n, _, _ in parsed:
        (target / "work" / n).mkdir(parents=True, exist_ok=True)

    print(f"created cook: {target}")
    print("participants: " + ", ".join(
        f"{n} ({f}{', ' + m if m else ''})" for n, f, m in parsed))
    if any(m for _, _, m in parsed):
        print("             pinned models are written into brief.yaml; verify "
              "them with `multicooker models <flavor>`")
    print()
    print("next steps:")
    print(f"  1. $EDITOR {target}/BRIEF.md          # describe the task")
    print(f"  2. cp <ref-files> {target}/raw/      # any reference material")
    print(f"  3. $EDITOR {target}/brief.yaml       # tweak timeout, participants, judges")
    print(f"  4. multicooker doctor {name}          # check creds/docker before cooking")
    print(f"  5. multicooker cook {name}            # launch all participants")
    return 0
