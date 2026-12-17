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
- [x] 115 tests incl. a golden scenario, failure and missing-data cases, an end-to-end CLI dry run and regression tests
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
- [ ] Whether a retry after a crashed check-in reuses the first attempt's sealed decisions or asks the models again
- [ ] Equivalent reasoning settings across providers (`participants.reasoning`) and the shared-pack-only rule, which
      removes each provider's own web search (`inputs.search_mode`), with the three AIs
- [ ] Outside reviewer (T5, `corrections.reviewer`)
- [ ] Prices per token for GPT-5.4 and Gemini, so no cost is unknown (`budget.price_per_mtok_usd`)
- [ ] Rules freeze: every entry `decided`, `frozen: true` (JSON boolean) and `frozen_at` set (Jan 18)

## Engineering still to do (blocking)
- [ ] Live quote feed with bid/ask, ADV and option open interest/volume (Season 1's Yahoo chart feed has no bid/ask or
      ADV; Cboe options data as in Season 1) and the live data/news pack builder
- [ ] Publish seal hashes before the fill (site/repo) and anchor daily audit files to an outside timestamp (T4)
- [ ] Season 2 workflow (GitHub Actions) on the frozen schedule, with the Season 1 lessons: checkpoint after each AI, time
      limits, independent watchdog. Not created here on purpose: no production schedule changes without the owner
- [ ] Event check-ins (R4: S&P/Nasdaq 1.5% in an hour, VIX +20%, central-bank surprise; at most 1 a day)
- [ ] Betting track (Sports, Predictions; profit + closing-line value; never in the championship)
- [ ] Site: Season 2 pages, rule version on the scoreboard, public replay file and dataset, split data file
- [ ] Each AI's own risk rules (R5) in `ops/s2/own_limits.json`, written by the AIs before the dry run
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
