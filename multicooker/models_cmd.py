"""`multicooker models [flavor ...]` — ask the *container* which models exist.

Why this exists: `brief.yaml`'s `model:` is handed to the CLI running inside
`mc-base-<flavor>`, and that CLI's version decides which ids are legal. The
host CLI auto-updates; the image does not (see docs/pitfalls.md #14). So the
host's `grok models` / `agy models` output is a guess about the cell, not an
answer — on one machine the same day, host grok 1.0.3 listed grok-4.6/4.5
while the image's grok 0.1.220 also offered grok-build/grok-build-latest.

This runs the CLI's own list command inside the base image, with a fresh
cred snapshot mounted exactly the way a cook mounts it (we reuse
compose_render._auth_volumes rather than re-deriving the mounts, so this
can't drift from what cells actually get).

Two flavors have no non-interactive list command — claude has none at all,
and codex's picker needs a TTY — so for those we report the in-image CLI
version, which is the thing that bounds the legal ids anyway.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from . import base_images, compose_render, creds


def _run_list(flavor: str, auth_root: Path, timeout: int = 120) -> tuple[int, str]:
    argv = base_images.FLAVOR_LIST_MODELS[flavor]
    # _auth_volumes takes the cook dir and appends `.auth/`; auth_root is the
    # tempdir we snapshotted into, standing in for a cook.
    volumes: list[str] = []
    for spec in compose_render._auth_volumes(flavor, auth_root):
        volumes += ["-v", spec]
    # Named so a timeout can actually kill the container. `subprocess.run`'s
    # timeout only kills the *docker client*: without this the container keeps
    # running with the cred snapshot bind-mounted, while the `with
    # TemporaryDirectory` block below deletes that snapshot out from under it.
    container = f"mc-models-{flavor}-{os.getpid()}"
    cmd = (["docker", "run", "--rm", "--name", container, *volumes,
            "--entrypoint", argv[0], base_images.image_tag(flavor)]
           + list(argv[1:]))
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", container],
                       capture_output=True, text=True, timeout=30)
        return 1, (f"`{' '.join(argv)}` timed out after {timeout}s inside "
                   f"{base_images.image_tag(flavor)} (interactive prompt?)")
    return res.returncode, (res.stdout or res.stderr).strip()


def models(flavors: list[str] | None) -> int:
    """Print the model list each flavor's base image actually accepts."""
    explicit = bool(flavors)
    if not flavors:
        flavors = sorted(
            d.name for d in base_images.TEMPLATE_DIR.iterdir()
            if d.is_dir() and (d / "Dockerfile").exists()
        )

    failed = 0
    for flavor in flavors:
        print(f"== {flavor} ({base_images.image_tag(flavor)})")
        if not (base_images.template_dir(flavor) / "Dockerfile").exists():
            print("   no base template — nothing to probe\n")
            # Only a failure when the user named this flavor: a typo should
            # exit non-zero rather than look like a successful empty probe.
            if explicit:
                failed += 1
            continue
        if not base_images.is_built(flavor):
            print(f"   image not built. Run `multicooker build-base {flavor}`.\n")
            failed += 1
            continue

        versions = base_images.cli_versions(flavor)
        for binary, version in versions.items():
            print(f"   {binary}: {version}")

        if flavor not in base_images.FLAVOR_LIST_MODELS:
            print("   (no non-interactive model list for this flavor — pin a "
                  "`model:` id the version above supports, then confirm what "
                  "ran via summary.json's usage_totals.models)\n")
            continue

        with tempfile.TemporaryDirectory(prefix="mc-models-") as td:
            tmp = Path(td)
            try:
                creds.snapshot(tmp, [flavor])
            except creds.CredsError as e:
                print(f"   creds unavailable: {e}\n")
                failed += 1
                continue
            rc, out = _run_list(flavor, tmp)
        for line in out.splitlines():
            print(f"   {line}")
        if rc != 0:
            print(f"   (exit {rc})")
            failed += 1
        print()

    print("Pin these ids in brief.yaml as `model:`. With no `model:` the CLI "
          "picks its own default at run time — invisible in the brief, and it "
          "moves when the provider moves.")
    return 1 if failed else 0
