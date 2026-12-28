# Season 2 race runner: technical foundation (Dec 16, 2026, NOT launched)

Built from `ops/SEASON2.md` and `ops/review/SEASON2_DECISIONS.md`. Separate from Season 1: nothing in `ops/rivals.py`,
its workflows or `ops/src/` is imported or changed. Standard library only (Python 3.11+, `zoneinfo`). No network in tests
or dry runs; no workflow or schedule was created. Launch checklist: `ops/S2_LAUNCH_READINESS.md`.

## Run it (offline)

```bash
cd ops && python3 -m unittest discover -s s2/tests -t .
```

```bash
python3 ops/s2/cli.py dry-run --out /tmp/s2-dry
```

```bash
python3 ops/s2/cli.py replay --audit /tmp/s2-dry/audit.jsonl
```

```bash
python3 ops/s2/cli.py readiness
```

Also `report --audit FILE` (budget and uptime from the record), `estimate` (pre-season cost from the config) and `live`
(refuses; exit 2).

## How one check-in works (`runner.run_checkin`)

1. **Rules.** `config/season2.json` holds every rule with a status: `decided` (owner), `agreed` (three AIs; owner or freeze
   pending), `provisional` (a build default, not agreed), `open` (no value). `live` mode calls `assert_final()` first and
   refuses unless every entry is `decided` and `frozen` is JSON `true` with a `frozen_at` time (a string such as
   `"false"` is refused outright). A provisional entry stays provisional when only its value changes. An `open` value raises `Undecided` wherever code needs it
   (the holiday schedule, the loss rule): nothing falls back to a silent default. Every run records the config hash and
   the list of rules that are not final; dry-run output is labelled provisional.
2. **Shared data pack** (`datapack.py`, T3): one timestamped pack per slot; refused if any item is stamped after the pack
   or the pack is too old. Its SHA-256 goes into every AI's sealed decision.
3. **Same prompt** (`prompt.py`, D2): the frozen system text plus a user message whose only per-AI parts are the AI's name
   and its own books. A test checks that the template hash is identical across AIs.
4. **One calling path** (`participants.py`, T1): explicit pinned model IDs from the config; the request names only the
   pinned model; the reply's reported model must equal it (or an ID listed in `accept_reported`), otherwise it is a
   `model_mismatch` miss, never a trade. Retries use the same model only. No provider web search (inputs are the shared
   pack), no Anthropic server-side `fallbacks`, no OpenRouter `models` list. Refusals, truncations, timeouts, missing keys
   and unpinned models are misses with a reason, counted in uptime. A retry waits `participants.retry_wait_s` first
   (provisional; dry runs only record the wait). A failing price feed is a per-symbol data miss.
5. **Seal** (`decision.py`, T2): each answer is parsed (bad orders are rejected and recorded), then sealed: orders, model,
   prompt hash, pack hash, reply hash and time, hashed with SHA-256. Benchmarks are sealed the same way. All seals are
   recorded and listed in a `seals_published` record **before any post-decision quote is fetched**.
6. **One post-decision quote per symbol** (R2): first quote stamped after the latest seal + the minimum delay, no older
   than 60 s at the fill; the same quote fills every AI's order in that symbol. Each quote keeps its source, quote time,
   fetch time and a `quote_id` hash. A quote with a NaN, text, negative or missing price, unreadable times or the wrong
   symbol is a `bad_quote` data miss: it never reaches a fill, a mark or the record's canonical form.
7. **Fills** (`fills.py`, pure function): buys at the ask and sales at the bid, else the published house estimate (R1);
   options only at bid/ask; commissions by asset class; delayed feeds; liquidity (1% of ADV, options OI >= 500, nonzero bid,
   spread <= 10% of mid, contracts cap) (R3); division limits and each AI's own written limits are checked **after** the
   trade on a copy, and a breaking order is refused and counted (R5). Data misses (no quote) are never counted against an AI.
   A halted market fills nothing, and a short needs the feed to report borrow (`halted`, `borrow_available`); neither is
   counted against the AI (T7 in the Nov 1 plan, a proposal). An exit above 1% of ADV is never counted either; by default it fills up to the cap (`liquidity.closing_over_adv`,
   provisional). Ranks use the unrounded score (the rules name no rounding); `score` is the 6-decimal display value.
   Malformed orders are listed as `invalid_order` and never counted as refused attempts (R5 counts limit breaks), so the
   uptime report's `counted_refused_attempts` always equals the books'.
8. **Books** (`book.py`): marks, financing (margin interest, borrow fee, cash interest), dividends and splits; a missing
   mark keeps the last one and is flagged `stale_marks`.
9. **Standings** (`scoring.py`): Return / max(worst drop, floor) with floors 5/10/20%, competition ranks, equal rank points
   across divisions, ineligibility for a breach in Strict/Standard, "Biggest profit" in Unrestricted, and the index,
   60/40 and random-trader benchmarks after the same costs (R7). The loss rule is an open decision (see below).
10. **Audit** (`audit.py`): every step above is an append-only, hash-chained JSON line (prompts in full, model requested
    and reported, tokens, cost, attempts, latency, the reply, misses, refusals, quotes, fills, standings). Changing,
    removing or reordering a line breaks the chain.

## The record is the source of truth (Dec 20)

`run_checkin` refuses a state that differs from what the audit record implies (`StateMismatch`); rebuild it with
`runner.state_from_record(records)`. A slot whose run already completed is never run again (`DuplicateRun`); a crashed,
incomplete run may still be retried (how retries should work is an owner decision). Quotes must be fetched and received
(by the runner's own clock) after the seal manifest was published, and not be stale on receipt. Replay also re-validates
every recorded quote and corporate action, re-derives every sealed decision from the AI's recorded answer (or the
benchmark rules), checks the stored standings content, and that all AIs got the same system prompt and template.
Corrections apply only with `signed_off: true` from the reviewer named in `corrections.reviewer` (still open, so none
applies today) and only to price and volume fields (a fail-closed build choice). Live mode also requires the prompt on
disk to be the approved text and the state's own risk rules to equal `ops/s2/own_limits.json`.

## Accelerated synthetic rehearsal (`rehearse.py`, Dec 29)

`python3 ops/s2/cli.py rehearse --out NEWDIR` runs every scheduled check-in of five session dates (default Feb 1-5, 2027;
70 check-ins) in about 25 s with fake models and generated quotes, through `checkin.run_slot`, then replays the record and
reports status, watchdog and daily digests in `summary.json`. It is NOT the planned public dry run and not observed
trading days. The shipped rules refuse to run while rules are open, so it uses TEST stand-ins for the open rules, in
memory only (no config change), and says so in every output. Same seed, same bytes.

## Invariant tests (Dec 29)

`tests/model.py` is an independent model of the fill rules, written from the documented rules and sharing no code with
`fills.py`. `tests/test_invariants.py` runs 6,000 seeded cases (`tests/fuzzgen.py`: mostly valid orders, with invalid and
boundary values) through both and requires the same outcome and the same numbers (price, quantity, commission, cost,
cash, position), an unchanged book on every refusal, and an untouched input. A sensitivity test changes twelve engine
rules one at a time and requires the same seeds to notice each. Also: hand-computed boundary cases at every limit, a
parser test whose validity is known by construction, garbage input that must never raise, and a 12-slot random season that
must replay exactly. About 2 s; a failure prints the seed and the full case. Limits: the model can share a
misunderstanding of a rule with the engine (the boundary cases are the check on that); the generator covers stocks, ETFs,
crypto and options with single quotes, not multi-day paths.

## Provenance and the status report (Dec 29)

Every run_start records which code and runtime produced the run: `runner.code_sha` (SHA-256 over ops/s2/*.py and the
prompt files, by relative path and content, so it is the same in any checkout), the Python version and the platform. No
filesystem path and no secret is recorded. Replay lists code changes between runs and says whether the replaying code is
the code that wrote the last run; records written before this (no `runner` field) still replay and are listed as such.
It is reported, never used to pass or fail a run. `cli.py status --audit FILE --now TIME` is one read-only report (file
health, run states, replay, watchdog, readiness): exit 0 ok, 1 attention, 2 blocked (missing, cut-off or broken file, a
cut run, replay refused or inexact). It never says the season is ready and shows only the record's file name.

## Commit and crash states (Dec 29)

A run is COMMITTED once its standings are in the record; replay, the state rebuild and the duplicate-slot check all use
that one definition, so a committed slot is never run again (also when only its `run_end` line is missing). The result
(fills, refusals, financing, corporate actions, standings, run_end) is written as one batch in a single write. A record
with no committed run accepts only the fresh state the rules give. `cli.py audit-runs --audit FILE` lists every run as
committed, committed_unterminated, incomplete (nothing applied) or cut (result lines without standings; exit 7). A cut run
is refused everywhere and never repaired by the code: how to recover it is an open decision (ops/S2_DECISION_PACKET.md).

## Record integrity and recovery (`audit.py`)

One writer per record: `checkin.run_slot` holds an OS lock (`<record>.lock`) for the whole check-in, a second writer is
refused at once (`AuditBusy`), and every append first checks that the file still ends at this writer's head. A record with
an unfinished last write is never read or written as complete. `cli.py audit-inspect --audit FILE` diagnoses read-only
(exit 0 ok, 5 truncated tail, 6 broken); `cli.py audit-recover --audit FILE --out NEW` writes a NEW verified copy without
the unfinished last write and never changes the original. Limits and the security self-assessment: ops/S2_SECURITY_NOTES.md.

## The feed contract (`feeds.py`)

The feed is an open decision; nothing picks or calls one. `feeds.check_source(source, symbols, not_before, now, cfg)` and
`cli.py feedcheck --capture FILE ...` check any quote source (or quotes captured to a JSON-lines file) against the contract
the runner enforces, list which capabilities it has (bid/ask, volume, halt status, borrow, option open interest), and say
what the current rules do without them: e.g. a last-price-only chart feed passes the contract, but every stock/ETF/crypto
order is refused for unknown volume and every short for unknown borrow. `RecordedQuoteSource` replays a capture offline;
one bad line refuses the whole file, and live mode refuses it as a fixture source.

## One check-in per process (`checkin.py`)

`checkin.run_slot(audit, slot, now, mode, parts)` (and `cli.py checkin --audit --slot --now --scenario` for dry runs) runs
ONE scheduled slot with state rebuilt from the audit record alone, as a scheduler starting a fresh process per slot would.
The slot must be in the configured schedule, at or before `now`, inside the season and not completed; a day whose
schedule needs an open rule is refused. The caller picks the slot: whether missed slots are caught up is not decided.
Live mode keeps every gate of `run_checkin` and refuses today.

## Watchdog detector (`watchdog.py`; Nov 19 lessons, three AIs)

`cli.py watchdog --audit FILE --now TIME` reads the record only and reports: chain intact, replay deterministic,
interrupted runs, the budget hard stop, and missed check-ins. A slot counts as missed only once the NEXT scheduled slot has
begun with no run for it, so no time threshold is invented. A day whose schedule depends on an open rule is reported
`cannot_verify`, never healthy. Exit codes: 0 ok, 1 problems, 3 cannot verify. It sends nothing: where alerts go, how many
AI misses should alert and the reminder interval are open (`watchdog.alert_channel`), and the sender and an outside
scheduler are not built, so the readiness item `watchdog` still fails. `--now` is self-reported, not an outside timestamp.

## Seal publication and the daily digest (`publish.py`, T2, T4: proposals, owner approval pending)

After the seals are recorded and BEFORE any quote is fetched, the runner builds a deterministic seal manifest (the seals,
config hash, data-pack hash and the audit chain head at that moment) and hands it to a publisher; if publishing fails,
nothing fills. Where it is published (`publication.seal_destination`) and which outside timestamp service anchors the
daily digest (`publication.anchor_service`) are open rules, and no real publisher or anchoring exists yet, so live mode
refuses. `LocalDirPublisher` (dry runs) writes the manifest to a local folder and says it is not a publication. Replay
checks each run's manifest. `cli.py digest --audit FILE --day YYYY-MM-DD` gives a day's deterministic fingerprint.
No time in a manifest, receipt or digest is an independently verified timestamp: all are self-reported, and
`outside_timestamp` stays null. A receipt is an allowlist: it must say `outside_timestamp: null` and `anchored: false`
explicitly, unknown fields (such as a "verified" claim) are refused, and in live mode it must be a real publication.

## Replay and corrections (`replay.py`, T4, T6)

`replay()` rebuilds every run from the audit record alone with the same `apply_run()` the runner used, checks every seal,
checks that every quote came after the seals were published and matches its own hash and recomputed mid, and compares
each run's standings hash AND every fill, refusal, financing and corporate-action line it wrote. It also ties every sealed
decision to the records it hashes (the data pack, the prompt the AI got and the answer it gave). Determinism is always checked first WITHOUT corrections, so a correction cannot hide a
mismatch. A correction is a new record (ticket, target quote, new values, reason, reviewer, sign-off); only signed-off
corrections are applied (a correction may fix data but never a quote's symbol or identity, the corrected quote must pass
the feed checks and still come after the seals; others are listed as rejected or unmatched, never applied), in a second pass that lists the standings they change. A sealed decision (an AI's words and
orders) can never be corrected. Runs are taken in record order; a run that stopped before its standings (a crash) is
listed as `incomplete` and skipped, but one that has fills or a run_end without standings is refused. A retry of the
same slot gets its own run_id (`-r2`, ...); an explicit duplicate run_id is refused.

A run's slot may not be older than the last completed run (a retry of the same slot is allowed); corporate actions are
checked before any record. Known limits: until the record is anchored to an outside timestamp, someone able to rewrite
the whole file (and re-chain it) could drop the last run entirely, or forge a malformed-order line (those are not
re-derived); and a retry after a crash asks the models again (a second, paid answer, after the
first attempt's seal hashes may already be visible). Whether a retry should reuse the first attempt's sealed decisions is
a rules question for the owner and the three AIs.

## Budget and uptime (`observe.py`)

Read only from the audit record, no API call: spend per AI (the provider's reported cost, else tokens x the configured
price; unknown stays unknown, never zero), the US$600 cap, an alert at the configured fraction, a projection over the
remaining schedule (a call is counted when the provider answered, even with an unusable answer, since it is billed) and,
if it would go over, slots skipped for **all** AIs at once. Uptime: slots, answers, misses by
reason, longest run of misses, data misses by symbol, refusals by reason.

## Tests (`tests/`)

`test_regressions.py` (one or more tests per review finding of Dec 17: non-finite and boolean numbers, malformed replies
and network errors, corrections and tampering, benchmark legs, exits over ADV, live gates, run ids, NaN usage, bad feed
quotes, cut runs), `test_units.py` (config, schedule incl. DST and holidays, pinned models and retries, provider refusals, prompt and pack
equivalence, parsing and seals, fills, costs, liquidity, options, shorts, financing, corporate actions, scoring, audit
chain) and `test_e2e.py` (the golden scenario `fixtures/scenario_basic.json` against `fixtures/golden_basic.json`,
seal-before-quote order, one quote for everyone, no fallback, replay, tampering, corrections, missing quotes, all models
down, stale marks, stale pack, live refusal, the budget cap and projection, and the CLI). Change the golden file only on
purpose: `S2_UPDATE_GOLDEN=1` and say why in the commit.

## Not built yet (see the checklist)

Live quote feed with bid/ask, volume and option open interest; the live data/news pack builder; the Season 2 workflow
(deliberately not created); publishing seals and audit files and anchoring them (OpenTimestamps); event check-ins (R4);
the betting track (Sports, Predictions, closing-line value); the site's Season 2 pages; R6 behaviour stats.
