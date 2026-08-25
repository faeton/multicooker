"""Base-image staleness detection — version parsing, recipe stamping, drift.

No docker: every `subprocess.run` is stubbed. What's under test is the logic
that decides "this image is not what you think it is" (docs/pitfalls.md #14).
"""

from __future__ import annotations

from pathlib import Path

from multicooker import base_images as bi
from multicooker import doctor as doc


class _R:
    """Stand-in for subprocess.CompletedProcess."""
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def _patch_run(monkeypatch, handler):
    """Route base_images' subprocess.run through `handler(cmd) -> _R`."""
    monkeypatch.setattr(bi.subprocess, "run",
                        lambda cmd, *a, **kw: handler(cmd))


# --- version parsing -------------------------------------------------------

def test_parse_version_handles_every_cli_banner_shape():
    # Each CLI prints its version differently; we only need the first
    # dotted-numeric run.
    assert bi.parse_version("2.1.227 (Claude Code)") == (2, 1, 227)
    assert bi.parse_version("codex-cli 0.147.0") == (0, 147, 0)
    assert bi.parse_version("1.1.13") == (1, 1, 13)
    assert bi.parse_version("grok 1.0.3 (1a29d5bc12d4)") == (1, 0, 3)


def test_parse_version_returns_none_when_absent():
    assert bi.parse_version(None) is None
    assert bi.parse_version("") is None
    assert bi.parse_version("error: not runnable") is None


def test_parse_version_orders_numerically_not_lexically():
    # The whole point: 0.9.0 must not sort above 0.133.0 the way strings do.
    assert bi.parse_version("codex-cli 0.133.0") < bi.parse_version("codex-cli 0.147.0")
    assert bi.parse_version("2.1.9") < bi.parse_version("2.1.150")


# --- recipe stamping -------------------------------------------------------

def test_dockerfile_sha_tracks_content(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(bi, "TEMPLATE_DIR", tmp_path)
    (tmp_path / "claude").mkdir()
    df = tmp_path / "claude" / "Dockerfile"
    df.write_text("FROM node:22-slim\n")
    first = bi.dockerfile_sha("claude")
    assert first and len(first) == 64
    assert bi.dockerfile_sha("claude") == first          # stable
    df.write_text("FROM node:22-slim\nARG X=1\n")
    assert bi.dockerfile_sha("claude") != first          # content-sensitive


def test_dockerfile_sha_none_when_missing(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(bi, "TEMPLATE_DIR", tmp_path)
    assert bi.dockerfile_sha("nosuch") is None


def test_image_recipe_sha_reads_label(monkeypatch):
    _patch_run(monkeypatch, lambda cmd: _R(0, "abc123\n"))
    assert bi.image_recipe_sha("claude") == "abc123"


def test_image_recipe_sha_none_for_unstamped_or_missing_image(monkeypatch):
    # Docker prints "<no value>" when the label key is absent — an image
    # built before stamping existed, which must not read as a real hash.
    _patch_run(monkeypatch, lambda cmd: _R(0, "<no value>\n"))
    assert bi.image_recipe_sha("claude") is None
    _patch_run(monkeypatch, lambda cmd: _R(1, "", "No such image"))
    assert bi.image_recipe_sha("claude") is None


def test_built_at_parses_nanosecond_timestamps(monkeypatch):
    # Docker emits 9 fractional digits; datetime.fromisoformat accepts 3 or 6.
    _patch_run(monkeypatch,
               lambda cmd: _R(0, '"2026-06-14T10:11:12.123456789Z"\n'))
    when = bi.built_at("claude")
    assert when is not None and when.year == 2026 and when.month == 6
    assert when.tzinfo is not None


def test_cli_versions_marks_a_missing_binary_as_an_error(monkeypatch):
    # The probe shells out; a missing CLI must not be recorded as a version.
    # Regression guard for `bin --version | head`, whose exit status is head's,
    # so a "not found" message would have been stored as the version string.
    def fake(cmd, *a, **kw):
        assert cmd[:3] == ["docker", "run", "--rm"]
        script = cmd[-1]
        assert "if v=$(" in script and "| head -1" in script
        return _R(0, "claude\terror: not runnable\n")
    monkeypatch.setattr(bi.subprocess, "run", fake)
    assert bi.cli_versions("claude") == {"claude": "error: not runnable"}


def test_cli_versions_reports_every_binary_of_a_multi_cli_flavor(monkeypatch):
    monkeypatch.setattr(
        bi.subprocess, "run",
        lambda cmd, *a, **kw: _R(0, "claude\t2.1.232\ncodex\tcodex-cli 0.147.0\n"))
    # triad bundles claude+codex+grok; a binary with no row must surface as an
    # error rather than silently vanishing from the report.
    got = bi.cli_versions("triad")
    assert got["claude"] == "2.1.232"
    assert got["codex"] == "codex-cli 0.147.0"
    assert got["grok"].startswith("error:")


def test_cli_versions_handles_docker_failure(monkeypatch):
    monkeypatch.setattr(bi.subprocess, "run",
                        lambda cmd, *a, **kw: _R(1, "", "No such image\n"))
    assert bi.cli_versions("claude") == {"claude": "error: No such image"}


def test_built_at_keeps_negative_utc_offset(monkeypatch):
    # Clamping the fractional seconds must not eat the offset with it.
    _patch_run(monkeypatch,
               lambda cmd: _R(0, '"2026-06-14T10:11:12.123456789-05:00"\n'))
    when = bi.built_at("claude")
    assert when is not None
    assert when.utcoffset() is not None
    assert when.utcoffset().total_seconds() == -5 * 3600


def test_built_at_none_on_bad_output(monkeypatch):
    _patch_run(monkeypatch, lambda cmd: _R(0, "not json\n"))
    assert bi.built_at("claude") is None


# --- ensure_built ----------------------------------------------------------

def _fake_repo(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setattr(bi, "TEMPLATE_DIR", tmp_path)
    (tmp_path / "claude").mkdir()
    (tmp_path / "claude" / "Dockerfile").write_text("FROM node:22-slim\n")
    return tmp_path


def test_ensure_built_rebuilds_when_recipe_changed(tmp_path: Path, monkeypatch):
    _fake_repo(tmp_path, monkeypatch)
    monkeypatch.setattr(bi, "is_built", lambda flavor: True)
    monkeypatch.setattr(bi, "image_recipe_sha", lambda flavor: "stale-sha")
    calls: list[tuple[str, bool]] = []
    monkeypatch.setattr(bi, "build",
                        lambda flavor, force=False: calls.append((flavor, force)))
    bi.ensure_built(["claude"])
    # Editing a base Dockerfile used to be a no-op forever; now it rebuilds.
    assert calls == [("claude", True)]


def test_ensure_built_leaves_matching_image_alone(tmp_path: Path, monkeypatch):
    _fake_repo(tmp_path, monkeypatch)
    monkeypatch.setattr(bi, "is_built", lambda flavor: True)
    monkeypatch.setattr(bi, "image_recipe_sha",
                        lambda flavor: bi.dockerfile_sha(flavor))
    calls: list[str] = []
    monkeypatch.setattr(bi, "build",
                        lambda flavor, force=False: calls.append(flavor))
    bi.ensure_built(["claude"])
    assert calls == []


def test_ensure_built_does_not_rebuild_unstamped_image(tmp_path: Path, monkeypatch,
                                                       capsys):
    # An image from before stamping can't be proven stale — warn, don't
    # silently rebuild everyone's images out from under them.
    _fake_repo(tmp_path, monkeypatch)
    monkeypatch.setattr(bi, "is_built", lambda flavor: True)
    monkeypatch.setattr(bi, "image_recipe_sha", lambda flavor: None)
    calls: list[str] = []
    monkeypatch.setattr(bi, "build",
                        lambda flavor, force=False: calls.append(flavor))
    bi.ensure_built(["claude"])
    assert calls == []
    assert "build-base --force" in capsys.readouterr().out


def test_ensure_built_builds_missing_image(tmp_path: Path, monkeypatch):
    _fake_repo(tmp_path, monkeypatch)
    monkeypatch.setattr(bi, "is_built", lambda flavor: False)
    calls: list[tuple[str, bool]] = []
    monkeypatch.setattr(bi, "build",
                        lambda flavor, force=False: calls.append((flavor, force)))
    bi.ensure_built(["claude"])
    assert calls == [("claude", False)]


# --- doctor --images -------------------------------------------------------

def _patch_doctor_image(monkeypatch, *, image_v, host_v, age=1.0, built=True):
    # Default: recipe stamp matches, so only the axis under test can warn.
    monkeypatch.setattr(doc.base_images, "image_recipe_sha", lambda flavor: "same")
    monkeypatch.setattr(doc.base_images, "dockerfile_sha", lambda flavor: "same")
    monkeypatch.setattr(doc.base_images, "is_built", lambda flavor: built)
    monkeypatch.setattr(doc.base_images, "age_days", lambda flavor: age)
    monkeypatch.setattr(doc.base_images, "cli_versions",
                        lambda flavor: {"claude": image_v})
    monkeypatch.setattr(doc.base_images, "host_cli_version",
                        lambda binary: host_v)


def test_check_images_warns_when_image_behind_host(monkeypatch):
    _patch_doctor_image(monkeypatch, image_v="2.1.150 (Claude Code)",
                        host_v="2.1.227 (Claude Code)")
    level, msg = doc._check_images("claude")
    assert level.strip() == "WARN"
    assert "behind the host CLI" in msg


def test_check_images_ok_when_versions_match(monkeypatch):
    _patch_doctor_image(monkeypatch, image_v="2.1.227 (Claude Code)",
                        host_v="2.1.227 (Claude Code)")
    level, _msg = doc._check_images("claude")
    assert level.strip() == "OK"


def test_check_images_ok_when_image_ahead_of_host(monkeypatch):
    # A newer image than the host is fine — the image is what runs.
    _patch_doctor_image(monkeypatch, image_v="2.1.232 (Claude Code)",
                        host_v="2.1.227 (Claude Code)")
    level, _msg = doc._check_images("claude")
    assert level.strip() == "OK"


def test_check_images_ok_when_host_cli_absent(monkeypatch):
    # A host that drives cooks without the CLI installed isn't drift.
    _patch_doctor_image(monkeypatch, image_v="2.1.227 (Claude Code)", host_v=None)
    level, msg = doc._check_images("claude")
    assert level.strip() == "OK"
    assert "not installed" in msg


def test_check_images_warns_on_old_image(monkeypatch):
    _patch_doctor_image(monkeypatch, image_v="2.1.227 (Claude Code)",
                        host_v="2.1.227 (Claude Code)",
                        age=doc._IMAGE_STALE_DAYS + 5)
    level, msg = doc._check_images("claude")
    assert level.strip() == "WARN"
    assert "days old" in msg


def test_check_images_warns_when_recipe_unverifiable(monkeypatch):
    # ensure_built won't rebuild an unstamped image, so doctor has to be the
    # one that says the drift fix isn't covering it yet.
    _patch_doctor_image(monkeypatch, image_v="2.1.227 (Claude Code)",
                        host_v="2.1.227 (Claude Code)")
    monkeypatch.setattr(doc.base_images, "image_recipe_sha", lambda flavor: None)
    monkeypatch.setattr(doc.base_images, "dockerfile_sha", lambda flavor: "abc")
    level, msg = doc._check_images("claude")
    assert level.strip() == "WARN"
    assert "current base Dockerfile" in msg


def test_check_images_warns_when_image_missing(monkeypatch):
    _patch_doctor_image(monkeypatch, image_v="x", host_v="x", built=False)
    level, msg = doc._check_images("claude")
    assert level.strip() == "WARN"
    assert "build-base" in msg


def test_check_images_warns_on_unreadable_version(monkeypatch):
    # A probe that returns something non-version-shaped must not pass as
    # healthy — that's the case where we can't tell if the image is current.
    _patch_doctor_image(monkeypatch, image_v="?", host_v="2.1.227 (Claude Code)")
    level, msg = doc._check_images("claude")
    assert level.strip() == "WARN"
    assert "could not be parsed" in msg


def test_check_images_surfaces_probe_failure(monkeypatch):
    _patch_doctor_image(monkeypatch, image_v="error: probe timed out",
                        host_v="2.1.227 (Claude Code)")
    level, msg = doc._check_images("claude")
    assert level.strip() == "WARN"
    assert "probe failed" in msg


# --- shipped recipes -------------------------------------------------------

def test_every_flavor_base_ships_a_node_runtime():
    """A cell has to be able to run what it writes.

    Participants and judges are routinely asked to `npm install`, build and run
    a suite inside the container. agy regressed here: its CLI is a standalone
    binary rather than an npm package, so the recipe sat on `debian:12-slim`
    and the cell had no `node`/`npm` at all — it could not execute one line it
    wrote, and the judge scoring it fell back to grading the README
    (cook 260825-hitreg, 2026-08-25).
    """
    for flavor in bi.FLAVOR_BINS:
        dockerfile = bi.TEMPLATE_DIR / flavor / "Dockerfile"
        assert dockerfile.is_file(), f"{flavor}: no shipped Dockerfile"
        froms = [line.split()[1] for line in dockerfile.read_text().splitlines()
                 if line.strip().lower().startswith("from ")]
        assert froms, f"{flavor}: recipe declares no FROM"
        assert any(image.startswith("node:") for image in froms), (
            f"{flavor}: base is {froms!r} — cells need a node runtime to build "
            "and test submissions, whatever the CLI itself ships as"
        )
