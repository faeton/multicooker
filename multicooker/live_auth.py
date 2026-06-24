"""Live subscription-auth probe — catch dead tokens *before* a long cook.

`creds.snapshot()` (and `doctor`'s creds check) only verify that a creds file
or Keychain entry is *present*: a dead refresh token still parses as a valid
file, so presence alone can't tell you the session is live. That gap is exactly
what wastes a cook — a participant container boots, the CLI finds its creds,
then drops into an interactive re-login and burns the whole timeout doing
nothing (observed: grok timing out after 10 min "waiting for auth code").

This module mirrors the host-side `agent-creds-check`/`twc` pattern: actually
*run* each CLI with a trivial prompt and look for auth-failure markers in the
output. A cook snapshots the host's creds, so a live token on the host implies a
live snapshot — probing the host CLI is a fast, faithful proxy that needs no
container build.

Cheapness: results are cached per-flavor under a 6h TTL stamp (same horizon as
`twc`), so back-to-back cooks don't re-probe or re-burn a sliver of quota.

Caveat: if a flavor's CLI isn't on PATH (e.g. a headless orchestrator that only
relays snapshotted creds), we can't live-probe it — that's reported as SKIP, not
a failure, so it never blocks a cook on a host where the binary simply isn't
installed. The presence check in `creds.py` still guards those.
"""

from __future__ import annotations

import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Per-flavor host probe: a one-shot, non-interactive prompt that must print
# something on a live session. Mirrors agent-creds-check's PROBES exactly so the
# two stay in sync. triad is not here — it expands to its three sub-CLIs.
PROBES: dict[str, list[str]] = {
    "codex":  ["codex", "exec", "--skip-git-repo-check", "Reply with exactly: OK"],
    "claude": ["claude", "--print", "Reply with exactly: OK",
               "--dangerously-skip-permissions"],
    "grok":   ["grok", "-p", "Reply with exactly: OK"],
    "agy":    ["agy", "-p", "Reply with exactly: OK"],
}

# triad runs a claude lead plus codex & grok reviewers in one cell, so it needs
# all three sessions live. dummy needs no creds.
FLAVOR_EXPANSION: dict[str, tuple[str, ...]] = {
    "triad": ("claude", "codex", "grok"),
    "dummy": (),
}

# Substrings that mean "the session is dead", not "the task failed". Same set
# agent-creds-check greps for.
FAIL_MARKERS = (
    "unauthenticated", "please run /login", "not logged in", "login expired",
    "invalid_grant", "401", "403", "authentication", "re-authenticate",
    "token expired", "waiting for auth code", "sign in", "login timed out",
)

PROBE_TIMEOUT_S = 45
DEFAULT_TTL_S = 6 * 60 * 60  # 6h, matching twc's stamp horizon

# Statuses
OK = "OK"
AUTH_FAIL = "AUTH_FAIL"
ERROR = "ERROR"
TIMEOUT = "TIMEOUT"
SKIP = "SKIP"  # CLI not installed here — cannot probe, do not fail the cook

_GOOD = (OK, SKIP)


def _stamp_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME", os.path.join(os.path.expanduser("~"), ".cache"))
    return Path(base) / "multicooker" / "live-auth"


def _stamp(flavor: str) -> Path:
    return _stamp_dir() / f"{flavor}.ok"


def _is_fresh(flavor: str, ttl: int) -> bool:
    s = _stamp(flavor)
    try:
        age = time.time() - s.stat().st_mtime
    except OSError:
        return False
    return age < ttl


def _mark_ok(flavor: str) -> None:
    try:
        d = _stamp_dir()
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{flavor}.ok").touch()
    except OSError:
        pass


def expand_flavors(flavors: list[str]) -> list[str]:
    """Map cook flavors to the concrete host CLIs to probe (triad→3, dummy→none)."""
    out: list[str] = []
    for f in flavors:
        if f in FLAVOR_EXPANSION:
            out.extend(FLAVOR_EXPANSION[f])
        elif f in PROBES:
            out.append(f)
        # unknown flavor: nothing to probe (creds.py already rejects it)
    # stable, de-duplicated
    seen: dict[str, None] = {}
    for f in out:
        seen.setdefault(f, None)
    return list(seen)


def _run(cmd: list[str], timeout: int) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout,
        stdin=subprocess.DEVNULL, cwd="/tmp",
    )


def probe_one(flavor: str, timeout: int = PROBE_TIMEOUT_S,
              runner=_run) -> tuple[str, str, str, float]:
    """Probe one host CLI. Returns (flavor, status, detail, elapsed_s).

    `runner` is injectable so the classification logic is unit-testable without
    spawning real CLIs.
    """
    cmd = PROBES.get(flavor)
    if cmd is None:
        return flavor, SKIP, "no host probe defined", 0.0
    t0 = time.monotonic()
    try:
        r = runner(cmd, timeout)
    except FileNotFoundError:
        return flavor, SKIP, f"`{cmd[0]}` not on PATH — cannot live-probe", time.monotonic() - t0
    except subprocess.TimeoutExpired:
        return flavor, TIMEOUT, f">{timeout}s (likely an interactive re-login)", time.monotonic() - t0
    except OSError as e:  # pragma: no cover - defensive
        return flavor, ERROR, str(e), time.monotonic() - t0
    out, err = (r.stdout or ""), (r.stderr or "")
    low = (out + err).lower()
    tail = (err.strip().splitlines() or [""])[-1][:160]
    if r.returncode == 0 and out.strip():
        return flavor, OK, "", time.monotonic() - t0
    if any(m in low for m in FAIL_MARKERS):
        return flavor, AUTH_FAIL, tail or "auth-failure marker in output", time.monotonic() - t0
    return flavor, ERROR, tail or f"exit={r.returncode}", time.monotonic() - t0


def probe(flavors: list[str], timeout: int = PROBE_TIMEOUT_S,
          runner=_run) -> list[tuple[str, str, str, float]]:
    """Probe the concrete CLIs for `flavors` concurrently (wall ≈ slowest one)."""
    targets = expand_flavors(flavors)
    if not targets:
        return []
    with ThreadPoolExecutor(max_workers=len(targets)) as ex:
        return list(ex.map(lambda f: probe_one(f, timeout, runner), targets))


def gate(flavors: list[str], *, ttl: int = DEFAULT_TTL_S, force: bool = False,
         timeout: int = PROBE_TIMEOUT_S, quiet: bool = False,
         runner=_run) -> tuple[bool, list[tuple[str, str, str, float]]]:
    """Live-probe `flavors`, honoring the per-flavor TTL stamp.

    Returns (ok, results). `ok` is False only if a probe came back AUTH_FAIL /
    TIMEOUT / ERROR — SKIP (CLI absent) and cached-fresh flavors never fail the
    gate. On a clean probe the flavor's OK stamp is refreshed.
    """
    targets = expand_flavors(flavors)
    if not targets:
        return True, []

    if force:
        to_probe = targets
        cached = []
    else:
        to_probe = [f for f in targets if not _is_fresh(f, ttl)]
        cached = [f for f in targets if _is_fresh(f, ttl)]

    results: list[tuple[str, str, str, float]] = [
        (f, OK, "cached (fresh < ttl)", 0.0) for f in cached
    ]
    if to_probe:
        if not quiet:
            print(f"[auth] live-probing {', '.join(to_probe)} "
                  f"(session liveness, not just creds presence)…", flush=True)
        probed = probe(to_probe, timeout, runner)
        for r in probed:
            f, status, _detail, _dt = r
            if status in _GOOD:
                _mark_ok(f)
        results.extend(probed)

    bad = [r for r in results if r[1] not in _GOOD]
    if not quiet:
        for f, status, detail, dt in results:
            mark = {OK: "OK ", SKIP: "SKIP", AUTH_FAIL: "FAIL",
                    TIMEOUT: "FAIL", ERROR: "WARN"}.get(status, "WARN")
            suffix = f"  {detail}" if detail else ""
            took = f" {dt:.1f}s" if dt else ""
            print(f"  [{mark}] {f} auth: {status}{took}{suffix}", flush=True)
    return (len(bad) == 0), results


def remediation(results: list[tuple[str, str, str, float]]) -> str:
    """One-line-per-failed-flavor fix instructions for the caller to print."""
    cmds = {
        "claude": "claude /login",
        "codex":  "codex login",
        "grok":   "grok login",
        "agy":    "agy   # complete the Google sign-in, then quit",
    }
    lines = []
    for f, status, _detail, _dt in results:
        if status in _GOOD:
            continue
        lines.append(f"  - {f}: {status} → re-auth on the host: `{cmds.get(f, f + ' login')}`")
    return "\n".join(lines)
