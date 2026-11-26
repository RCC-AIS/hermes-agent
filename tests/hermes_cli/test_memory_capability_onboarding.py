import json

import pytest

from hermes_cli.memory_capabilities import MemoryCapabilityError, submit_bounded_journal, write_capabilities


@pytest.mark.parametrize(("level", "can_read", "can_journal"),
                         [("NONE", False, False), ("READ", True, False), ("READ_WRITE", True, True)])
def test_capability_levels_are_explicit_and_bounded(tmp_path, level, can_read, can_journal):
    write_capabilities(tmp_path, participant_id="fixture-agent", level=level)
    caps = json.loads((tmp_path / "memory_capabilities.json").read_text())
    assert caps["level"] == level
    if can_read:
        from hermes_cli.memory_capabilities import load_capabilities
        load_capabilities(tmp_path).authorize("retrieve", participant_id="fixture-agent")
    else:
        with pytest.raises(MemoryCapabilityError):
            from hermes_cli.memory_capabilities import load_capabilities
            load_capabilities(tmp_path).authorize("retrieve", participant_id="fixture-agent")
    if can_journal:
        assert submit_bounded_journal("sanitized fixture observation", participant_id="fixture-agent", profile_dir=tmp_path).is_file()
    else:
        with pytest.raises(MemoryCapabilityError):
            submit_bounded_journal("sanitized fixture observation", participant_id="fixture-agent", profile_dir=tmp_path)


def test_journal_cannot_impersonate_or_exfiltrate(tmp_path):
    write_capabilities(tmp_path, participant_id="fixture-agent", level="READ_WRITE")
    with pytest.raises(MemoryCapabilityError):
        submit_bounded_journal("fixture", participant_id="hermes", profile_dir=tmp_path)
    with pytest.raises(MemoryCapabilityError):
        submit_bounded_journal("api_key=fixture-secret", participant_id="fixture-agent", profile_dir=tmp_path)
    with pytest.raises(MemoryCapabilityError):
        submit_bounded_journal("x" * 4001, participant_id="fixture-agent", profile_dir=tmp_path)


def test_legacy_hermes_without_capability_file_keeps_explicit_compatibility(tmp_path):
    profile = tmp_path / "hermes-chief"
    profile.mkdir()
    assert not (profile / "memory_capabilities.json").exists()
    journal = submit_bounded_journal("sanitized legacy fixture", participant_id="hermes", profile_dir=profile)
    assert journal.name == "hermes.jsonl"
    with pytest.raises(MemoryCapabilityError):
        submit_bounded_journal("fixture", participant_id="codex", profile_dir=profile)
