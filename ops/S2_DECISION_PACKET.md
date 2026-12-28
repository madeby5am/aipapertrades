# Season 2 decision packet (Dec 28, 2026), for the owner

Nothing here is approved. Each "Recommended" option is Claude's suggestion only; the three AIs have not voted on it and the
owner has not decided it. A decision takes effect only when the owner sets the entry in `ops/s2/config/season2.json` to
`decided` (and, at the freeze, `frozen: true` with `frozen_at`). Live mode refuses until then. Dates: rules freeze Jan 18,
dry run Feb 1-5, race Feb 8 to Apr 2, 2027. Status today: 20 blocking readiness items fail; 18 rules open, 23 provisional,
11 agreed by the AIs and awaiting the owner (`python3 ops/s2/cli.py readiness`).

Order = what unblocks the most, and what engineering is waiting for.

## Who said what (recorded positions, with sources)
Only positions written in the repository are listed; nothing is inferred. "Agreed" = the three AIs agreed; no item below
has the owner's approval except where marked DECIDED.
- DECIDED by the owner (Dec 16, ops/SEASON2.md): dates, lineup (the same three AIs), Claude through the same runner (T1),
  open source under MIT (T4 part), US$600 cap, ~15 check-ins a day.
- Agreed by Claude, Gemini and ChatGPT, owner approval pending: the Nov 1 plan incl. T1-T8 (sealed orders, shared data pack,
  replay, OpenTimestamps, outside reviewer, correction protocol, golden tests), benchmarks (index, 60/40, random trader),
  27 of 28 items unanimous (ops/review/season2-r1-nov1.json, season2-r2-nov1.json; the split, on adding Llama, is moot after
  the Dec 16 lineup decision); R1-R8 costs, fills and liquidity (ops/review/realworld-oct31.json, Oct 31); floors 5/10/20%
  and equal rank points (ops/review/SEASON2_DECISIONS.md, Oct 30).
- Loss rule: Gemini and ChatGPT called it fair for Season 1's "Best risk manager" award (ops/review/risk-formula-oct30.json,
  Oct 30). Never asked for Season 2.
- Unrestricted (ops/review/risk-split-oct30.json, Oct 30): ChatGPT 3x-5x leverage, no position over 35%; Gemini 3x-5x,
  uncapped. UNRESOLVED disagreement. ChatGPT also proposed "max 50% deployed" in Strict; not in the draft config.
- Market impact: ChatGPT alone asked for a depth model "to settle before launch" (realworld-oct31); Gemini said fixed costs
  "mostly cover" it (ops/review/limits-oct30.json, gemini-3.1-pro-preview). UNRESOLVED.
- Schedule list: Claude's draft (Dec 16), not voted. Everything marked "Recommended" below: this build's suggestion only.
- GPT-6.3 Astra: no recorded position on any Season 2 rule (only named as a participant in the Dec 16 review of the site's
  Season 2 wording, ops/review/S2_COPY_DRAFTS_DEC16.md).
The exact questions to relay to Gemini, Claude and GPT-6.3 Astra are in ops/S2_REVIEW_REQUEST.md (not sent).

## 1. Data feed (`ops/SEASON2.md`: "paid real-time data", open). Unblocks: `live_feeds`, and the realism of every fill
- A. Free chart feed (as Season 1): no bid/ask, volume, halt status or borrow. Every order fills at the house cost estimate,
  the 1%-of-volume cap cannot be checked (orders refused under `liquidity.on_missing_adv: refuse`), and **every short is
  refused** (borrow unknown). Cost: US$0.
- B. A paid feed with quotes, volume, halts and borrow availability. Real bid/ask fills; shorts possible. Cost: outside the
  US$600 model cap; price unknown here.
- Recommendation (this build's, corrected Dec 28): A free last-price-only feed is NOT a basis for the scored season. Under
  the current fail-closed rules it refuses every stock, ETF and crypto order (no volume, with `liquidity.on_missing_adv:
  refuse`, provisional) and every short (no borrow data); and a last price is no credible public basis for bid/ask fills
  or a halt check. "A plus no shorts" alone would therefore still fill nothing. Any free-feed path is a PRIVATE, UNSCORED
  REHEARSAL only, until the missing evidence (fill basis, volume, halts) and the rules for it are resolved. These rules are
  not changed here and no fail-closed check is weakened. For the scored season the open question is which feed provides
  bid/ask, volume, halt status and borrow, with rights that allow what the site publishes. No vendor is approved; the
  adapter is built only after the choice.
- Public sources the owner's team cited (pages viewed by the team as documentation; this session did not open them; no
  vendor's feed was accessed or used and no terms were accepted; nothing below is a permission, an approval or a price):
  - Alpaca, support page of Nov 2022 (https://alpaca.markets/support/redistribute-alpaca-api): Alpaca API data cannot be
    redistributed. Current agreements, any special rights and how derived outputs (e.g. published prices or fills) are
    treated are unverified.
  - Twelve Data (https://support.twelvedata.com/en/articles/9935903-us-stock-market-data): its standard real-time venues
    account for about 5% of US trading volume; full-market real-time needs contact with sales and an extra licence;
    historical and end-of-day data are described as 100%. Not inferred: consolidated bid/ask, suitability for fills,
    distribution rights, a total quote or price.
  - Nasdaq trading halts RSS (https://nasdaqtrader.com/Trader.aspx?id=TradeHaltRSS): free, updates once a minute each
    trading day and must not be queried more often. A research candidate only, NOT sufficient evidence for a real-time
    no-fill halt gate: rights, latency, completeness and recovery are unverified. The team viewed its linked terms PDF as
    documentation only; the feed was not accessed or used and its terms were not accepted; no permission is inferred.
- Evidence tool: `python3 ops/s2/cli.py feedcheck --capture <quotes.jsonl> ...` on a sample of a candidate feed's quotes
  says which capabilities it has and what the current rules would refuse. A last-price-only chart feed: with
  `liquidity.on_missing_adv: refuse` (provisional) EVERY stock/ETF/crypto order is refused, not only shorts, unless the
  adapter computes average daily volume from the feed's daily bars, or that rule is changed.

## 2. Models (`participants`, `budget.price_per_mtok_usd`). Unblocks: `models_pinned`, `model_prices_known`, `budget_estimate_within_cap`
- The owner decides the models himself (owner, Dec 28). No model ID or route is researched, selected, recommended or
  pinned here. What the code needs once decided: each AI's exact model ID (and any reported IDs to accept), its provider,
  and its per-token prices, entered in `participants` and `budget.price_per_mtok_usd` with status decided.

## 3. Schedule. Unblocks: `schedule_complete`, the budget estimate, the watchdog's checks on those days
- Holidays (`season.holiday_schedule`, Feb 15 and Mar 26): A. weekday schedule (14 check-ins) B. weekend schedule (8).
  Recommended: B (US markets closed; crypto, sports and Asia still covered; fewer paid calls).
- 8:35 p.m. "Shanghai open" (`schedule.shanghai_open_days`): A. ET weekday evenings (runs Friday, when Shanghai is closed
  Saturday; misses Sunday's Monday open) B. Sunday to Thursday evenings. Recommended: B (matches the slot's purpose).
- Missed slots: A. never caught up (the watchdog reports them) B. run the most recent missed slot. Recommended: A for launch.

## 4. Scoring (`scoring.loss_rule`). Unblocks: `loss_rule_decided`
- A. Plain ratio Return / max(drop, floor): simplest, but a loss with a BIGGER drop scores better (found Oct 30).
- B. Season 1's loss rule: return x max(drop, floor) / floor^2 for losses, so a bigger drop always scores worse.
- Recommended: B.

## 5. Divisions and money (`divisions`, `book.currency`, `book.start_cash`, `fills.commission`, `financing.*`). Unblocks: `rules_decided`
- Currency: A. US$ (the instruments are US$-priced; Season 2 has no FX code) B. C$ as Season 1 (needs an FX layer built).
  Recommended: A. Starting cash: 100,000 per division (Season 1's figure).
- Unrestricted: position cap 35% (ChatGPT) or none (Gemini); leverage 3x to 5x. Recommended: 35% and 3x (fewer one-bet
  outcomes). Strict/Standard markets and limits: confirm the Oct 30 drafts in the config.
- Commissions and margin/borrow/cash rates: placeholders today; enter real figures.

## 6. Integrity (T2, T4, T5, prompts). Unblocks: `seal_publication`, `outside_timestamp_anchoring`, `outside_reviewer`, `prompt_approved`
- Seal destination (`publication.seal_destination`): A. a public append-only file in this repository, committed before the
  fill B. the site C. an outside service. Recommended: A (no new service; note GitHub's commit time is not an independent
  timestamp, hence the anchor below).
- Record storage: a simulated season (Dec 28) grew the audit record by about 5.8 MB per 120 check-ins (prompts are kept in
  full), so about 35 MB for the season. Where it is kept and published (one growing file in the repository would add tens
  of MB to the history per commit) belongs with this decision. Replay of a whole season takes seconds.
- Anchoring (`publication.anchor_service`): OpenTimestamps (named in the plan; free; needs its client and network access in
  the workflow) or none (then no outside timestamp may be claimed). Recommended: OpenTimestamps for the daily digest.
- Outside reviewer (`corrections.reviewer`): a named person; until then no correction can be applied.
- Prompt: the three AIs review `ops/s2/prompts/system_v1.txt` (now DRAFT v1); the owner records the approved text's SHA-256
  in `prompts.approved_system_sha`. Also decide `inputs.search_mode` (shared data pack only = no provider web search) and
  `participants.reasoning` (equivalent settings across providers).

## 7. Operations. Unblocks: `watchdog`, `run_time_limit`, `scheduler`
- Alerts (`watchdog.alert_channel`): Season 1's way (a GitHub issue plus a private Telegram note to the owner) or another;
  alert after how many consecutive missed slots (recommended: 1 missed slot, or 2 misses in a row for one AI).
- Whole-run time limit: recommended 20 minutes inside a 30-minute job; at the limit, AIs not yet sealed count as misses and
  the run completes (the others' seals stand).
- Retry after a crashed run: A. ask the models again B. retry only if no seals were published yet, otherwise record the
  slot as missed. Recommended: B (no second answer after seals may be visible; no double spend).
- Recovering a CUT run (proposal only, not chosen; Dec 29). Since Dec 29 a run's result is written in one write, so a
  killed job leaves all of it or none. A torn write (power loss, full disk) could still leave fill lines without
  standings. Replay, the state rebuild and every later check-in then refuse the record (fail closed), and it is never
  changed. `cli.py audit-runs` shows the run as `cut`. To continue the season someone must decide, case by case or as a
  rule: A. void the run with an appended, signed operator record (the sealed decisions are not executed; the slot counts
  as missed) B. complete it from the record (the sealed decisions and the post-decision quotes are all recorded, so the
  fills and standings can be recomputed exactly and appended) C. stop and investigate by hand every time.
  Not built: none of A-C. Related and also open: whether an INCOMPLETE run (stopped before any result) is retried.
- Wait before a same-model retry (`participants.retry_wait_s`, 15 s provisional = Season 1's precedent only).

## 8. Trading details. Unblocks: `option_expiry`, `limit_stop_orders`, `market_impact`, `event_checkins`
- Simplest launch: options out of Unrestricted, market orders only, the agreed fixed costs plus the 1%-of-volume cap as the
  impact model, no event check-ins. Each can be added later between seasons. Otherwise decide:
  option expiry (official close vs last trade; cash at intrinsic value vs exercise); limit orders (fill price, partial-fill
  share, lifetime; stops yes/no); impact formula; event-check-in data source and what a central-bank surprise is.
- Halts: require the feed to report halt status (a missing flag then refuses) or not. Borrow recall on an open short:
  forced cover at the next check-in (not counted against the AI) or hold. Data-pack quote age: a maximum per quote or none.

- Code version (proposal only, Dec 29): each run now records the runner's code fingerprint. Whether live mode must refuse
  any code other than a fingerprint the owner approved at the freeze (as it does for the prompt), and how a mid-season
  fix is then approved and announced, is not decided; today a code change is only reported by replay and the watchdog.

## 9. Approve or replace at the freeze
- 23 provisional build defaults (schedule lists, benchmarks, budget alerts, minimum fill delay 5 s, partial exits over the
  volume cap, retries, token caps, limits on orders per check-in) and 11 rules the AIs agreed (60 s quote age, cost
  rates, liquidity limits, floors, ineligibility, Biggest profit, sign-off).

## Manual (owner only) and the AIs
- Add `ANTHROPIC_API_KEY` (and confirm the others) as GitHub Actions secrets; prepay providers; 80% spending alerts.
- Each AI writes `ops/s2/own_limits.json` in the enforced form: `max_position` (0-1], `max_leverage` (> 0),
  `deny_symbols` (list). Other kinds of rule need building first.

## After the decisions (engineering, in order)
Feed adapter (1) -> publisher and anchoring (6) -> workflow calling `checkin.run_slot` with the run time limit (3, 7) ->
alert sender (7) -> trading details chosen in (8) -> live-feed dry run -> paid smoke test with the owner's OK -> public
dry run Feb 1-5.
