"""Live-auth probe — classification + gating logic (no real CLIs, no docker)."""

from __future__ import annotations

import subprocess

from multicooker import live_auth as la


class _R:
    """Stand-in for subprocess.CompletedProcess."""
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def _runner(returncode=0, stdout="OK", stderr=""):
    return lambda cmd, timeout: _R(returncode, stdout, stderr)


def test_expand_flavors_triad_and_dummy():
    # triad → its three sub-CLIs; dummy → nothing; dedup is stable.
    assert la.expand_flavors(["triad"]) == ["claude", "codex", "grok"]
    assert la.expand_flavors(["dummy"]) == []
    assert la.expand_flavors(["claude", "triad"]) == ["claude", "codex", "grok"]
    assert la.expand_flavors(["codex", "claude"]) == ["codex", "claude"]


def test_probe_one_live_session_is_ok():
    f, status, _detail, _dt = la.probe_one("claude", runner=_runner(0, "OK"))
    assert (f, status) == ("claude", la.OK)


def test_probe_one_detects_auth_failure_markers():
    for marker in ("invalid_grant", "Please run /login", "401 Unauthorized",
                   "Login timed out after 10 minutes", "waiting for auth code"):
        _f, status, _detail, _dt = la.probe_one(
            "grok", runner=_runner(1, "", marker))
        assert status == la.AUTH_FAIL, marker


def test_probe_one_nonzero_without_marker_is_error_not_authfail():
    _f, status, _detail, _dt = la.probe_one(
        "codex", runner=_runner(2, "", "some unrelated crash"))
    assert status == la.ERROR


def test_probe_one_missing_binary_is_skip():
    def boom(cmd, timeout):
        raise FileNotFoundError(cmd[0])
    _f, status, _detail, _dt = la.probe_one("agy", runner=boom)
    assert status == la.SKIP


def test_probe_one_timeout_is_failure():
    def slow(cmd, timeout):
        raise subprocess.TimeoutExpired(cmd, timeout)
    _f, status, _detail, _dt = la.probe_one("grok", runner=slow)
    assert status == la.TIMEOUT


def test_gate_passes_on_live_and_skipped(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    ok, results = la.gate(["claude"], force=True, runner=_runner(0, "OK"))
    assert ok is True
    # OK probe writes a fresh stamp so a second gate is cache-served.
    assert la._is_fresh("claude", la.DEFAULT_TTL_S)


def test_gate_fails_closed_on_dead_token(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    ok, results = la.gate(["grok"], force=True,
                          runner=_runner(1, "", "invalid_grant"))
    assert ok is False
    assert "grok login" in la.remediation(results)
    # A failed probe must NOT leave a fresh stamp.
    assert not la._is_fresh("grok", la.DEFAULT_TTL_S)


def test_gate_uses_ttl_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    la._mark_ok("codex")
    calls = []

    def tracking(cmd, timeout):
        calls.append(cmd)
        return _R(0, "OK")

    ok, _ = la.gate(["codex"], ttl=la.DEFAULT_TTL_S, runner=tracking)
    assert ok is True
    assert calls == []  # fresh stamp → no probe spawned


def test_gate_empty_for_dummy(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    ok, results = la.gate(["dummy"], force=True, runner=_runner(2, "", "boom"))
    assert ok is True and results == []
