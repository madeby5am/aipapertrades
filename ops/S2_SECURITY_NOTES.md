# Season 2 runner: security and integrity notes (Dec 28, 2026)

An engineering self-assessment of `ops/s2/` by the build, offline. Not an audit, certification or penetration test, and no
access, setting or credential was changed or used. Evidence = tests in `ops/s2/tests/` (run:
`cd ops && python3 -X dev -W error -m unittest discover -s s2/tests -t .`).

## Assessed, with evidence
- API keys: read from the environment at call time and sent only in request headers (Gemini's key is in a header, not
  the URL); never written to the audit record or state. Test: distinctive key values never appear in the record
  (test_audit_integrity.TestNoKeyInTheRecord).
- Untrusted model output: answers are parsed as JSON data only (never executed); every field is type- and range-checked
  (finite numbers, no booleans, size caps, known divisions and actions); one bad order is rejected alone, never the run
  (test_regressions, test_review2).
- Untrusted feed data: every quote field is validated (finite numbers, real booleans for flags, zoned times, symbol,
  source); bad quotes are data misses before any fill or record (test_main_review_coverage, test_feeds).
- Record integrity: hash chain; seals before quotes; manifests bound to the chain; replay re-derives decisions,
  refusals, fills and standings; corrections need the named reviewer and a real sign-off (test_review2, test_publication).
- One writer: an OS file lock for a whole check-in (a second writer is refused at once) plus a tail check on every
  append (a writer that bypasses the lock still cannot fork the chain). A lock held by a killed process is released by the
  OS (test_audit_integrity.TestOneWriter).
- Interrupted writes: a cut-off last line makes the record unreadable as complete (never written to); `cli.py
  audit-inspect` diagnoses it read-only; `cli.py audit-recover --out NEW` writes a NEW verified copy and never changes the
  original (kept byte for byte as evidence); any other damage is refused (test_audit_integrity.TestInterruptedWrites).
- Fail-closed live gate: rules decided and frozen (JSON boolean, freeze time), every readiness gate, real transport, a
  non-fixture feed, a real publisher, the approved prompt, the written own risk rules (test_requirements, test_review2).

- Idempotency after crashes (Dec 29): reproduced on d1c1301 and fixed: a run cut between its standings and its run_end
  could be run a second time while replay still reported deterministic; a non-fresh state on an empty record was accepted
  and produced a record replay refuses. Now one definition of committed, a fresh-state check, and a single-write commit
  (test_idempotency).

- Provenance (Dec 29): the code fingerprint, Python version and platform of every run are in the record; no path or
  secret is recorded (test_provenance_status).

- Fill engine vs an independent model (Dec 29): 60,000 seeded cases, no disagreement in outcome or numbers; each of twelve
  deliberately changed rules is detected (test_invariants; evidence kept outside the repo).

## Known gaps (not fixed here)
- `liquidity_zero_bid` is unreachable: an option quote without a positive bid is refused earlier as `no_price_basis`
  (options have no house estimate). Harmless dead branch, left in place.
- The code fingerprint is self-reported by the code that runs: it traces honest changes and mistakes; it does not prove
  which code ran against someone who can change the runner. Live mode does not yet require an approved fingerprint (an
  open decision).
- A run cut by a torn write between its fills and its standings wedges the record until an operator decides (void,
  complete from the record, or investigate); the code refuses and changes nothing. The single-write commit makes this
  unreachable by a killed process, not by power loss or a full disk.
- The lock relies on `fcntl` (Linux and macOS, as on GitHub's Linux runners); where it is missing the runner refuses to
  write rather than write unlocked. It is advisory: it protects against other runner processes, not against a person or
  program that edits the file directly (the tail check and the hash chain then expose the edit). It does not work across
  machines or on network file systems without lock support: one machine must own the record.
- Until seals are published outside and the daily digest is anchored (open decisions), anyone able to rewrite the whole
  file consistently could change history; the chain detects partial edits only.
- Prompt injection: news and data in the shared pack are untrusted text that every AI reads. Equal for all and never
  executed, but text could still try to steer the AIs; a source allowlist for the pack is not decided.
- No rate limiting or circuit breaker on provider calls beyond one same-model retry and per-call timeouts; no whole-run
  time limit yet (open decision).
- The audit record (~35 MB a season in a simulation) and its storage/publication are not decided.
- Recovery covers an unfinished last write only. Other damage needs a manual, reviewed investigation from a backup copy.
- No dependency risk from third-party packages (standard library only), but the Python version is not pinned in code.
