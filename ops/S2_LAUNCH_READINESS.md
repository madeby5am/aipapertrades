# Season 2 launch readiness (Dec 16, 2026)

Status: **NOT READY. The runner fails closed.** `python3 ops/s2/cli.py readiness` prints the live version of this list
and exits 1 until every blocking item passes. Dates: rules freeze Jan 18 · public dry run Feb 1-5 · Draft Day Feb 6-7 ·
race Feb 8 to Apr 2, 2027 (owner, Dec 16).

## Built and tested (offline, branch `claude/wizardly-allen-tavdu1`, not pushed)
- [x] One runner path for Claude, Gemini and ChatGPT with explicit pinned model IDs, the same prompt, pack, output cap and
      moment; reported model checked on every reply; no silent fallback (T1, T3)
- [x] Shared timestamped data pack with no look-ahead; post-decision quote provenance (source, times, hash) (T3, R2)
- [x] Sealed decisions before any quote is fetched; seals rechecked at fill and at replay (T2)
- [x] Configurable costs, commissions, liquidity, division and own risk limits (refuse and count), financing, corporate
      actions; scoring with floors and rank points; index, 60/40 and random-trader benchmarks after costs (R1-R3, R5, R7)
- [x] Hash-chained audit record of prompts, model IDs, tokens, costs, misses, refusals, quotes, fills, standings, corrections
- [x] Deterministic replay and the correction protocol (sign-off required) (T4 replay part, T6 mechanics)
- [x] Budget and uptime report from the record, US$600 cap, equal cuts for all AIs (no spending)
- [x] 234 tests incl. a golden scenario, failure and missing-data cases, an end-to-end CLI dry run and regression tests
      for every review finding (Dec 17)
- [x] Live mode checks every readiness gate inside the runner itself, not only in the CLI

## Owner decisions needed (each is an entry in ops/s2/config/season2.json; blocking)
- [ ] Gemini's exact API model ID; confirm `claude-opus-5-5` and `gpt-5.4`. OpenAI's API reports a dated snapshot, so with
      only `gpt-5.4` in `accept_reported` every ChatGPT reply would be a model mismatch: pin the snapshot (not guessed here) and
      OpenAI direct vs OpenRouter for ChatGPT (`participants`)
- [ ] How Feb 15 and Mar 26 count: weekday or weekend schedule (`season.holiday_schedule`)
- [ ] Loss rule for the score: plain ratio (rewards a bigger drop on a loss) or Season 1's loss rule (`scoring.loss_rule`)
- [ ] Division markets and limits, Unrestricted's position cap (35% or none) and leverage (3-5x) (`divisions`)
- [ ] Currency and starting money (`book.currency`, `book.start_cash`)
- [ ] Commission figures, option contracts cap, margin, borrow and cash rates (`fills.commission`, `liquidity.*`, `financing.*`)
- [ ] Exits above 1% of ADV: fill up to the cap (build default) or refuse uncounted (`liquidity.closing_over_adv`)
- [ ] Which evenings the 8:35 p.m. "Shanghai open" check-in runs: ET weekday evenings or Sun-Thu evenings; the plan
      lists it under weekdays but labels it Shanghai open, and the two differ on Fridays, Sundays and holidays
      (`schedule.shanghai_open_days`, open; the code supports both)
- [ ] The wait before a same-model retry (`participants.retry_wait_s`, provisional 15 s = Season 1's precedent only)
- [ ] Data-pack quote age: fills are held to the 60 s limit (R2, a proposal), but quotes inside the pre-decision data pack
      are only shown with their quote time and bounded by the pack's own age (`inputs.max_pack_age_s`, provisional 300 s).
      Decide whether each pack quote also needs a maximum age (and how old a quote may be shown to the AIs).
- [ ] Whether a retry after a crashed check-in reuses the first attempt's sealed decisions or asks the models again
- [ ] Equivalent reasoning settings across providers (`participants.reasoning`) and the shared-pack-only rule, which
      removes each provider's own web search (`inputs.search_mode`), with the three AIs
- [ ] Outside reviewer (T5, `corrections.reviewer`)
- [ ] Prices per token for GPT-5.4 and Gemini, so no cost is unknown (`budget.price_per_mtok_usd`)
- [ ] Rules freeze: every entry `decided`, `frozen: true` (JSON boolean) and `frozen_at` set (Jan 18)

## Requirements added to the readiness gate (Dec 20; blocking, checked in code by `cli.py readiness`)
Sources are proposals (the Nov 1 plan is headed "owner's approval pending"; the Oct 31 items were agreed by the three AIs).
- [x] `halts_and_borrow_failures` (T7): built and self-tested. A halted market fills nothing; a short needs the feed to report
      borrow (`borrow_available`); neither is counted against the AI. Refusing when borrow is not reported is a fail-closed
      build choice. Not covered: a borrow recall on a short already held (needs a rule). Open choice: a quote that does
      not report `halted` at all is treated as trading today; whether the live feed must report halt status (and a missing
      flag then refuses) is to be decided with the feed.
- [ ] `option_expiry`: decide the settlement price (official close or last trade), cash at intrinsic value or exercise into
      shares, and when settlement runs.
- [ ] `limit_stop_orders` (R2): decide the fill price, the partial-fill size, the order lifetime, and whether stops exist.
- [ ] `market_impact`: decide the depth source, the size-based formula, and whether halts and queue position belong in it.
- [ ] `run_time_limit`: decide the whole-run limit (Season 1's 24 min is only a precedent) and what happens at the limit.
- [ ] `watchdog`: the detector is built and self-tested (`cli.py watchdog`: missed slots, interrupted runs, chain, replay,
      budget stop; open-rule days are `cannot_verify`). Decide `watchdog.alert_channel` (where alerts go), how many AI
      misses should alert and the reminder interval; then build the sender and an outside scheduler.
- [ ] `event_checkins` (R4): decide the data source and polling interval, and what counts as a central-bank surprise.
- [ ] `seal_publication` (T2, proposal): built offline: each run's seal manifest is handed to a publisher after the seals and
      before any quote, and nothing fills if publishing fails; replay checks the manifests. Decide `publication.seal_destination`
      (a public file in this repo, the site, or an outside service); then build the publisher for it.
- [ ] `outside_timestamp_anchoring` (T4, proposal): daily digests exist (`cli.py digest`) but are NOT anchored and no time in
      them is independently verified. Decide `publication.anchor_service` (the plan names OpenTimestamps), then build
      anchoring and proof verification (needs the network and its client, neither available here).
- [ ] `prompt_approved`: the three AIs review and the owner approves the exact system prompt; its SHA-256 goes into
      `prompts.approved_system_sha` (open). A text still marked DRAFT never passes.

## Engineering still to do (blocking)
- [ ] Live quote feed with bid/ask, ADV and option open interest/volume. The contract its adapter must pass, and a
      capability report from sample quotes, exist offline (`cli.py feedcheck`, Dec 28). (Season 1's Yahoo chart feed has no bid/ask or
      ADV; Cboe options data as in Season 1) and the live data/news pack builder
- [ ] Season 2 workflow (GitHub Actions) on the frozen schedule, calling the one-slot entrypoint `checkin.run_slot` (built Dec 28), with the Season 1 lessons: checkpoint after each AI, time
      limits, independent watchdog. Not created here on purpose: no production schedule changes without the owner
- [ ] Event check-ins (R4: S&P/Nasdaq 1.5% in an hour, VIX +20%, central-bank surprise; at most 1 a day)
- [ ] Betting track (Sports, Predictions; profit + closing-line value; never in the championship)
- [ ] Site: Season 2 pages, rule version on the scoreboard, public replay file and dataset, split data file
- [ ] Each AI's own risk rules (R5) in `ops/s2/own_limits.json`, written by the AIs before the dry run. The engine enforces
      only `max_position` (0-1], `max_leverage` (> 0) and `deny_symbols` (list); anything else is refused before any
      record (Dec 27), so a rule the AIs want beyond these needs building first.
- [ ] R6 stats (days held, stops moved), T8 summaries on the site, G1 triggers shown as tags

## Owner only (manual, never a chat)
- [ ] Add ANTHROPIC_API_KEY as a GitHub Actions secret yourself; confirm the Gemini and OpenAI keys
- [ ] Prepay or auto top-up each provider before Feb 1; 80% spending alerts in each console
- [ ] Confirm LICENSE part 1 now lists `ops/s2/` under MIT (added in this branch per T4)

## Before going live (in order)
1. Every box above ticked; `readiness` prints READY FOR LIVE: YES.
2. A short paid smoke test (one check-in per AI) only with the owner's OK, inside the cap.
3. Public dry run Feb 1-5 under the frozen rules; `replay` matches every run; uptime and budget reviewed daily.
4. Draft Day Feb 6-7; race from Feb 8.
