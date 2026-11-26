"""Governed shared-memory capabilities for newly created Hermes profiles.

The capability record is deliberately profile-local and allowlist-backed.  It is
not a replacement for the shared-memory protocol or Librarian review.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CAPABILITY_FILE = "memory_capabilities.json"
PROTOCOL_REFERENCE = "docs/memory/AGENT_MEMORY_ONBOARDING.md"
LEVELS = frozenset({"NONE", "READ", "READ_WRITE"})
MAX_JOURNAL_CHARS = 4000
LEGACY_PARTICIPANTS = {"hermes-chief": "hermes"}
_ID = re.compile(r"^[a-z][a-z0-9._-]{0,63}$")


class MemoryCapabilityError(PermissionError):
    """A memory operation is outside the profile's approved capability."""


@dataclass(frozen=True)
class MemoryCapabilities:
    participant_id: str
    role: str
    level: str
    allowed_operations: tuple[str, ...]
    journal_identity: str
    retrieval_scope: str
    cross_agent_learning_eligibility: str

    @classmethod
    def create(cls, *, participant_id: str | None = None, role: str = "agent",
               level: str = "NONE", allowed_operations: tuple[str, ...] = (),
               journal_identity: str | None = None, retrieval_scope: str = "none",
               cross_agent_learning_eligibility: str = "none") -> "MemoryCapabilities":
        level = str(level or "NONE").upper()
        if level not in LEVELS:
            raise ValueError(f"memory participation must be one of {sorted(LEVELS)}")
        participant_id = participant_id or ""
        if not _ID.fullmatch(participant_id):
            raise ValueError("participant_id must be a stable allowlisted identifier")
        if level == "NONE":
            allowed_operations = ()
        elif level == "READ":
            allowed_operations = tuple(op for op in allowed_operations if op == "retrieve") or ("retrieve",)
        else:
            allowed_operations = tuple(allowed_operations) or ("retrieve", "journal")
        if level == "READ_WRITE" and "journal" not in allowed_operations:
            raise ValueError("READ_WRITE requires the journal operation")
        if level != "READ_WRITE" and "journal" in allowed_operations:
            raise ValueError("journal access requires READ_WRITE")
        identity = journal_identity or participant_id
        if identity != participant_id:
            raise ValueError("journal identity must equal the trusted participant ID")
        return cls(participant_id, role, level, tuple(allowed_operations), identity,
                   retrieval_scope, cross_agent_learning_eligibility)

    def to_dict(self) -> dict[str, Any]:
        return {"participant_id": self.participant_id, "role": self.role, "level": self.level,
                "allowed_operations": list(self.allowed_operations), "journal_identity": self.journal_identity,
                "retrieval_scope": self.retrieval_scope,
                "cross_agent_learning_eligibility": self.cross_agent_learning_eligibility}

    def authorize(self, operation: str, *, participant_id: str | None = None) -> None:
        if participant_id != self.participant_id:
            raise MemoryCapabilityError("participant identity is not allowlisted for this profile")
        if operation not in self.allowed_operations:
            raise MemoryCapabilityError(f"memory operation '{operation}' is not approved for {self.level}")

    def authorize_journal(self, participant_id: str, content: str) -> None:
        self.authorize("journal", participant_id=participant_id)
        if len(content) > MAX_JOURNAL_CHARS:
            raise MemoryCapabilityError("journal entry exceeds the bounded size limit")
        lowered = content.lower()
        if any(marker in lowered for marker in ("api_key", "password", "secret", "token=")):
            raise MemoryCapabilityError("sensitive content is not permitted in a journal entry")


def write_capabilities(profile_dir: Path, **kwargs: Any) -> MemoryCapabilities:
    caps = MemoryCapabilities.create(**kwargs)
    (profile_dir / CAPABILITY_FILE).write_text(json.dumps(caps.to_dict(), indent=2) + "\n", encoding="utf-8")
    soul = profile_dir / "SOUL.md"
    instruction = (f"\n## Shared memory\nParticipation: {caps.level}; participant: {caps.participant_id}. "
                   f"Follow the canonical governed protocol ({PROTOCOL_REFERENCE}); never bypass its authority boundaries.\n")
    with soul.open("a", encoding="utf-8") as handle:
        handle.write(instruction)
    return caps


def load_capabilities(profile_dir: Path | None = None) -> MemoryCapabilities | None:
    if profile_dir is None:
        from hermes_constants import get_hermes_home
        profile_dir = get_hermes_home()
    path = profile_dir / CAPABILITY_FILE
    if not path.is_file():
        return None  # Existing profiles retain their established behavior.
    data = json.loads(path.read_text(encoding="utf-8"))
    data["allowed_operations"] = tuple(data.get("allowed_operations", ()))
    return MemoryCapabilities.create(**data)


def legacy_participant_id(profile_dir: Path | None = None) -> str | None:
    """Return the explicitly allowlisted identity for a pre-capability profile.

    This compatibility map preserves approved legacy Hermes access without
    treating an absent capability file as unrestricted access for new agents.
    """
    if profile_dir is None:
        from hermes_constants import get_hermes_home
        profile_dir = get_hermes_home()
    if (profile_dir / CAPABILITY_FILE).exists():
        return None
    return LEGACY_PARTICIPANTS.get(profile_dir.name)


def submit_bounded_journal(content: str, *, participant_id: str, profile_dir: Path | None = None) -> Path:
    caps = load_capabilities(profile_dir)
    if caps is not None:
        caps.authorize_journal(participant_id, content)
        journal_identity = caps.participant_id
    else:
        journal_identity = legacy_participant_id(profile_dir)
        if journal_identity is None or participant_id != journal_identity:
            raise MemoryCapabilityError("legacy profile journal identity is not allowlisted")
        if len(content) > MAX_JOURNAL_CHARS:
            raise MemoryCapabilityError("journal entry exceeds the bounded size limit")
    profile_dir = profile_dir or __import__("hermes_constants").get_hermes_home()
    journal_dir = profile_dir / "memories" / "journals"
    journal_dir.mkdir(parents=True, exist_ok=True)
    path = journal_dir / f"{journal_identity}.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"participant_id": journal_identity, "content": content}) + "\n")
    return path
