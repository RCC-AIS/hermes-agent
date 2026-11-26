# Governed agent memory onboarding

New Hermes profiles receive `memory_capabilities.json` at creation time. The
default is `NONE`; an explicit approval is required for `READ` or `READ_WRITE`.

Compatibility rule: an approved pre-capability `hermes-chief` profile with no
capability file retains its existing built-in memory access and may submit a
bounded journal only as the trusted legacy participant `hermes`. Absence is
not a default for newly created profiles; new profiles always receive an
explicit `NONE` record.

* `NONE`: no shared-memory retrieval or journal submission.
* `READ`: bounded retrieval only.
* `READ_WRITE`: bounded retrieval and bounded journal submission under the
  profile's trusted participant identity.

The capability record is profile-local and is validated by the runtime. A
participant ID is not accepted from journal text, and a journal may only be
written to that participant's own file. `USER.md` and `MEMORY.md` remain
protected from this cross-agent path. No level grants filesystem access,
governance changes, deletion, or Librarian promotion. Durable Decisions and
Lessons remain reviewer/Librarian governed.

Retrieval is relevance-first and bounded. The runtime does not inject all
journals, all lessons, the whole vault, or user history. Raw journal entries
are observations, not global lessons; reusable, supported, non-secret
observations require later review and provenance before curation.

## Onboarding checklist

- [ ] role and stable participant ID defined
- [ ] memory level explicitly approved (default `NONE`)
- [ ] retrieval and journal scopes defined
- [ ] cross-agent learning eligibility defined
- [ ] profile instruction references this protocol
- [ ] negative permission tests pass
- [ ] retrieval test passes; journal test passes for `READ_WRITE`
- [ ] USER.md/MEMORY.md, other journals, arbitrary paths, and impersonation are denied

## Hermes fork synchronization

`RCC-AIS/hermes-agent` is the tested fork. Its `upstream` remote remains
`https://github.com/NousResearch/hermes-agent.git`; `origin` is the RCC-AIS
fork. To synchronize, fetch upstream, review the diff, merge or rebase in a
dedicated branch, rerun sanitized and relevant upstream tests, then update the
immutable SHA in `RCC-AIS/hermes-runtime/scripts/fetch-upstream.sh`.

The runtime never follows a moving branch. Roll back by restoring the previous
known-good SHA in that script, rebuilding, and rerunning the disposable
`NONE`, `READ`, and `READ_WRITE` profile checks. GTK packages are a separate
desktop-CI concern and are not required for headless memory enforcement.

Memory v2 and automatic Librarian promotion are intentionally deferred.
