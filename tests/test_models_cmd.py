"""`multicooker models` — argv construction, cred lifetime, exit codes.

No docker, no real creds: `subprocess.run` and `creds.snapshot` are stubbed.
The interesting property is that a cred snapshot exists only for the duration
of the container run and never outlives it.
"""

from __future__ import annotations

from pathlib import Path

from multicooker import models_cmd as mc


class _R:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def test_run_list_mounts_creds_and_invokes_the_cli(tmp_path: Path, monkeypatch):
    seen: dict = {}

    def fake(cmd, *a, **kw):
        seen["cmd"] = cmd
        return _R(0, "grok-4.6\n")

    monkeypatch.setattr(mc.subprocess, "run", fake)
    rc, out = mc._run_list("grok", tmp_path)
    assert (rc, out) == (0, "grok-4.6")
    cmd = seen["cmd"]
    assert cmd[:3] == ["docker", "run", "--rm"]
    assert "--name" in cmd                      # killable on timeout
    assert cmd[cmd.index("--entrypoint") + 1] == "grok"
    assert cmd[-1] == "models"
    # The auth mount must come from compose_render, not a second hand-rolled
    # copy that could drift from what real cells get.
    mounts = [cmd[i + 1] for i, a in enumerate(cmd) if a == "-v"]
    assert any(str(tmp_path) in m and "/home/node/.grok/auth.json" in m
               for m in mounts)


def test_run_list_force_removes_the_container_on_timeout(tmp_path: Path,
                                                         monkeypatch):
    # subprocess.run's timeout kills the docker *client*; the container would
    # keep running with the cred snapshot mounted while the tempdir is deleted.
    calls: list[list[str]] = []

    def fake(cmd, *a, **kw):
        calls.append(cmd)
        if cmd[:2] == ["docker", "run"]:
            raise mc.subprocess.TimeoutExpired(cmd, kw.get("timeout", 1))
        return _R(0, "")

    monkeypatch.setattr(mc.subprocess, "run", fake)
    rc, out = mc._run_list("grok", tmp_path, timeout=1)
    assert rc == 1 and "timed out" in out
    rm = [c for c in calls if c[:3] == ["docker", "rm", "-f"]]
    assert rm, "timed-out container was never removed"
    name = calls[0][calls[0].index("--name") + 1]
    assert rm[0][3] == name


def test_creds_snapshot_is_gone_after_the_run(monkeypatch):
    # The snapshot must not outlive the probe. Record the path the container
    # was given, then assert it no longer exists once models() returns.
    recorded: dict = {}

    monkeypatch.setattr(mc.base_images, "is_built", lambda flavor: True)
    monkeypatch.setattr(mc.base_images, "cli_versions",
                        lambda flavor: {"grok": "grok 1.0.3"})

    def fake_snapshot(root: Path, flavors):
        (root / ".auth" / "grok").mkdir(parents=True)
        (root / ".auth" / "grok" / "auth.json").write_text("{}")
        recorded["root"] = root
        return root / ".auth"

    monkeypatch.setattr(mc.creds, "snapshot", fake_snapshot)
    monkeypatch.setattr(mc.subprocess, "run",
                        lambda cmd, *a, **kw: _R(0, "grok-4.6\n"))

    assert mc.models(["grok"]) == 0
    assert recorded["root"].exists() is False


def test_creds_error_is_reported_and_fails(monkeypatch):
    monkeypatch.setattr(mc.base_images, "is_built", lambda flavor: True)
    monkeypatch.setattr(mc.base_images, "cli_versions",
                        lambda flavor: {"grok": "grok 1.0.3"})

    def boom(root, flavors):
        raise mc.creds.CredsError("grok creds missing")

    monkeypatch.setattr(mc.creds, "snapshot", boom)
    assert mc.models(["grok"]) == 1


def test_unknown_flavor_exits_nonzero(monkeypatch, capsys):
    assert mc.models(["nosuchflavor"]) == 1
    assert "no base template" in capsys.readouterr().out


def test_unbuilt_image_exits_nonzero(monkeypatch):
    monkeypatch.setattr(mc.base_images, "is_built", lambda flavor: False)
    assert mc.models(["grok"]) == 1


def test_flavor_without_list_command_still_reports_versions(monkeypatch, capsys):
    # claude has no `models` subcommand; the CLI version is the useful answer.
    monkeypatch.setattr(mc.base_images, "is_built", lambda flavor: True)
    monkeypatch.setattr(mc.base_images, "cli_versions",
                        lambda flavor: {"claude": "2.1.232 (Claude Code)"})
    called: list = []
    monkeypatch.setattr(mc.creds, "snapshot",
                        lambda *a, **kw: called.append(a))
    assert mc.models(["claude"]) == 0
    out = capsys.readouterr().out
    assert "2.1.232" in out
    assert not called, "no creds should be snapshotted when there's nothing to probe"
