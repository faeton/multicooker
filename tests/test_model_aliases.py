"""Model-alias participant specs + judge-coverage warnings.

`parse_actor` is the grammar behind `--participants fable,opus,sonnet`, which
exists so a specific model is a first-class arm rather than a post-scaffold
hand-edit of brief.yaml.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from multicooker import brief_schema
from multicooker.new_cook import MODEL_ALIASES, new_cook, parse_actor, parse_participant


# --- grammar ---------------------------------------------------------------

def test_bare_flavor_pins_no_model():
    # A bare flavor must keep meaning "this flavor, whatever the CLI defaults
    # to" — aliases must not hijack flavor names.
    assert parse_actor("claude") == ("claude", "claude", None)
    assert parse_actor("codex") == ("codex", "codex", None)


def test_alias_expands_to_flavor_and_model():
    assert parse_actor("fable") == ("fable", "claude", "claude-fable-5")
    assert parse_actor("opus") == ("opus", "claude", "claude-opus-5")
    assert parse_actor("sonnet") == ("sonnet", "claude", "claude-sonnet-5")


def test_alias_works_on_the_right_of_a_rename():
    assert parse_actor("arm-a=opus") == ("arm-a", "claude", "claude-opus-5")


def test_explicit_flavor_colon_model_passes_through():
    # Escape hatch for ids no alias covers.
    assert parse_actor("x=claude:claude-opus-4-8") == ("x", "claude", "claude-opus-4-8")


def test_bare_flavor_colon_model_names_itself_after_the_flavor():
    # Not "claude:claude-opus-4-8" — that would become the participant name
    # and its work/ directory.
    assert parse_actor("claude:claude-opus-4-8") == (
        "claude", "claude", "claude-opus-4-8")


def test_haiku_alias():
    assert parse_actor("haiku") == ("haiku", "claude", "claude-haiku-4-5")


def test_double_equals_spec_is_unchanged():
    # Documented pre-existing behaviour (tests/test_parse_participant.py):
    # only the first `=` splits.
    assert parse_actor("a=b=c") == ("a", "b=c", None)


def test_named_flavor_without_alias_is_unchanged():
    assert parse_actor("claude-a=claude") == ("claude-a", "claude", None)


def test_bad_specs_raise():
    for spec in ("=claude", "claude=", "=", "a=claude:", "a=:m"):
        with pytest.raises(ValueError):
            parse_actor(spec)


def test_aliases_never_shadow_flavor_names():
    # If someone adds an alias named "codex", `--participants codex` would
    # silently change meaning for every existing cook.
    flavors = {"claude", "codex", "agy", "grok", "triad", "dummy"}
    assert not (set(MODEL_ALIASES) & flavors)


def test_a_real_flavor_template_beats_an_alias(tmp_path: Path, monkeypatch):
    # If someone adds templates/cook/participants/opus/, `opus` must mean that
    # flavor again — an alias may never shadow a flavor that actually exists.
    import multicooker.new_cook as nc
    monkeypatch.setattr(nc, "TEMPLATE_DIR", tmp_path)
    (tmp_path / "participants" / "opus").mkdir(parents=True)
    (tmp_path / "participants" / "opus" / "Dockerfile").write_text("FROM x\n")
    assert nc.parse_actor("opus") == ("opus", "opus", None)
    assert nc.parse_actor("a=opus") == ("a", "opus", None)


def test_colon_flavor_template_beats_the_model_grammar(tmp_path: Path, monkeypatch):
    import multicooker.new_cook as nc
    monkeypatch.setattr(nc, "TEMPLATE_DIR", tmp_path)
    (tmp_path / "participants" / "custom:v2").mkdir(parents=True)
    (tmp_path / "participants" / "custom:v2" / "Dockerfile").write_text("FROM x\n")
    assert nc.parse_actor("a=custom:v2") == ("a", "custom:v2", None)


def test_parse_participant_still_returns_two_tuple():
    # Kept as the 2-tuple view for callers that genuinely don't need the model.
    assert parse_participant("fable") == ("fable", "claude")
    assert parse_participant("claude") == ("claude", "claude")


# --- scaffolding -----------------------------------------------------------

def test_new_cook_writes_pinned_models(tmp_path: Path):
    rc = new_cook("modelcmp", tmp_path,
                  ["fable", "opus", "sonnet", "codex", "grok"])
    assert rc == 0
    cook = next(tmp_path.iterdir())
    cfg = yaml.safe_load((cook / "brief.yaml").read_text())
    by_name = {p["name"]: p for p in cfg["participants"]}
    assert by_name["fable"]["model"] == "claude-fable-5"
    assert by_name["opus"]["model"] == "claude-opus-5"
    assert by_name["sonnet"]["model"] == "claude-sonnet-5"
    # Unpinned arms must stay unpinned rather than gaining a guessed model.
    assert "model" not in by_name["codex"]
    assert "model" not in by_name["grok"]
    # All three claude arms share a flavor but are distinct participants.
    assert by_name["fable"]["flavor"] == by_name["opus"]["flavor"] == "claude"


def test_new_cook_still_accepts_plain_flavors(tmp_path: Path):
    assert new_cook("plain", tmp_path, ["claude", "codex"]) == 0
    cfg = yaml.safe_load((next(tmp_path.iterdir()) / "brief.yaml").read_text())
    assert all("model" not in p for p in cfg["participants"])


# --- judge coverage --------------------------------------------------------

def test_consult_reviewer_specs_carry_alias_models():
    # `--reviewers opus` must review AS opus, not as the claude default.
    from multicooker.consult import _reviewer_specs
    specs = _reviewer_specs(["opus", "grok"], {})
    by_name = {s["name"]: s for s in specs}
    assert by_name["opus"] == {"name": "opus", "flavor": "claude",
                               "model": "claude-opus-5"}
    assert "model" not in by_name["grok"]


def test_consult_configured_string_reviewers_carry_alias_models():
    from multicooker.consult import _reviewer_specs
    specs = _reviewer_specs(None, {"consult": {"reviewers": ["sonnet"]}})
    assert specs == [{"name": "sonnet", "flavor": "claude",
                      "model": "claude-sonnet-5"}]


def test_add_participant_writes_alias_model(tmp_path: Path):
    from multicooker.add_participant import add_participant
    assert new_cook("addtest", tmp_path, ["codex"]) == 0
    cook = next(tmp_path.iterdir())
    assert add_participant(cook.name, tmp_path, "fable") == 0
    cfg = yaml.safe_load((cook / "brief.yaml").read_text())
    added = [p for p in cfg["participants"] if p["name"] == "fable"][0]
    assert added == {"name": "fable", "flavor": "claude",
                     "model": "claude-fable-5"}


def _cfg(participants, judges, policy="require_distinct_flavor"):
    return {"participants": participants, "judges": judges,
            "judging": {"policy": policy}}


def test_warns_when_a_participant_has_no_distinct_flavor_judge():
    cfg = _cfg([{"name": "opus", "flavor": "claude"}],
               [{"name": "cj", "flavor": "claude"}])
    warns = " ".join(brief_schema.validate_warnings(cfg))
    assert "scored by NO judge" in warns


def test_warns_on_uneven_coverage():
    # The exact shape of a model bake-off with reference arms: claude arms get
    # both judges, the codex arm loses the codex judge to the same-flavor rule.
    cfg = _cfg(
        [{"name": "fable", "flavor": "claude"},
         {"name": "opus", "flavor": "claude"},
         {"name": "codex", "flavor": "codex"}],
        [{"name": "jc", "flavor": "codex"}, {"name": "ja", "flavor": "agy"}],
    )
    warns = " ".join(brief_schema.validate_warnings(cfg))
    assert "coverage is uneven" in warns
    assert "codex" in warns


def test_no_coverage_warning_when_symmetric():
    cfg = _cfg(
        [{"name": "fable", "flavor": "claude"},
         {"name": "opus", "flavor": "claude"},
         {"name": "sonnet", "flavor": "claude"}],
        [{"name": "jc", "flavor": "codex"}, {"name": "ja", "flavor": "agy"}],
    )
    warns = " ".join(brief_schema.validate_warnings(cfg))
    assert "coverage is uneven" not in warns
    assert "scored by NO judge" not in warns


def test_coverage_warning_only_under_require_distinct_flavor():
    # Under warn/allow_self nothing is dropped, so coverage can't be uneven.
    cfg = _cfg(
        [{"name": "fable", "flavor": "claude"},
         {"name": "codex", "flavor": "codex"}],
        [{"name": "jc", "flavor": "codex"}, {"name": "ja", "flavor": "agy"}],
        policy="warn",
    )
    warns = " ".join(brief_schema.validate_warnings(cfg))
    assert "coverage is uneven" not in warns
