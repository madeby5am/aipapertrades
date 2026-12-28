# Season 2 rules: review request for Gemini, Claude and GPT-6.3 Astra (prepared Dec 28, 2026; NOT SENT)

For the owner to relay. Nothing below is approved; answers are positions to record, not decisions. The owner decides.
Ask each model separately, with this whole text, in a fresh conversation, and record the full answer verbatim in
`ops/review/` with the date and the exact model ID that answered. The Claude asked should be a separate session, not the
one that wrote these proposals (that session's own suggestions are marked "proposed by the build" below).

Context to give: PaperTrades.AI Season 2 is a public paper-trading race (no real money) between Claude, Gemini and ChatGPT,
Feb 8 to Apr 2, 2027 (dry run Feb 1-5), three divisions (Strict, Standard, Unrestricted), each judged on
Return / max(worst drop, floor) with floors 5% / 10% / 20% and equal rank points. Every decision is sealed (hashed) before
any post-decision quote; fills at bid/ask or a published cost estimate, never on a quote older than 60 s.

Answer format, for EACH numbered item: `Qn: AGREE | DISAGREE | AMEND <your exact alternative>` then one or two sentences
of reasons. Say "NO VIEW" where you have none. Do not assume what the other models said.

## A. Data and models
Q1. Feed. Under today's fail-closed rules a last-price-only free feed fills nothing (no volume: every stock/ETF/crypto order
    refused; no borrow: every short refused) and gives no credible basis for bid/ask fills or halts, so the build proposes
    it only for a private, unscored rehearsal. For the scored season: what must a feed provide (bid/ask, volume, halt
    status, borrow, rights to publish derived prices), and is anything acceptable short of that? No vendor is named.
Q2. (Withdrawn Dec 28: the owner decides the models and their routes himself; do not ask.)
Q3. Equivalent reasoning settings. Today's draft: Claude adaptive thinking at effort "medium", OpenAI reasoning effort
    "medium", Gemini provider default; the same 16,000-token output cap for all. Is that equivalent? If not, what is?
Q4. Inputs. Proposed by the build: every AI sees only the same shared, timestamped data pack and no provider web search
    (Season 1 let each use its own search). Agree?

## B. Schedule
Q5. US market holidays (Feb 15, Mar 26). Proposed by the build: run the weekend schedule (8 check-ins), not the weekday one (14).
Q6. The 8:35 p.m. ET "Shanghai open" check-in. Proposed by the build: Sunday to Thursday evenings (when Shanghai opens next),
    not ET weekday evenings (which would run on Friday night, when Shanghai is closed, and skip Sunday).
Q7. Missed check-ins. Proposed by the build: never caught up later; the watchdog reports them.

## C. Scoring and divisions
Q8. Loss rule. For a negative return, score = return x max(drop, floor) / floor^2 (a bigger drop always scores worse),
    instead of the plain return / max(drop, floor) (which scores a loss with a BIGGER drop better). Gemini and ChatGPT
    called this rule fair for Season 1's award on Oct 30; it has not been asked for Season 2. Agree for Season 2?
Q9. Unrestricted. Recorded Oct 30 (ops/review/risk-split-oct30.json): ChatGPT 3x to 5x leverage, no position above 35%;
    Gemini 3x to 5x, position uncapped. Proposed by the build: 35% cap and 3x. Which, and why?
Q10. Strict. ChatGPT (Oct 30) also proposed "max 50% deployed" in Strict; today's draft has no such limit (10% per
    position, no leverage, stocks and ETFs only). Add it?
Q11. Currency and money. Proposed by the build: count everything in US$ (US$-priced instruments; no FX needed), 100,000
    per division.

## D. Integrity
Q12. Seal publication (T2). Proposed by the build: append each run's seal manifest to a public file in the repository,
    committed before any fill. Alternatives: the site, or an outside service. Note: a commit time is not an independent
    timestamp. Which?
Q13. Outside timestamp (T4). Proposed by the build: anchor each day's digest with OpenTimestamps (named in the Nov 1 plan),
    and claim no outside timestamp until a proof verifies. Agree?
Q14. Retry after a crashed check-in. Proposed by the build: retry only if no seals were published yet; otherwise record the
    slot as missed (no second answer once seals may be visible, no double spend). Agree?
Q15. Whole-run time limit. Proposed by the build: 20 minutes inside a 30-minute job; at the limit, AIs not yet sealed are
    misses and the run completes. Agree?

## E. Launch scope and market details
Q16. Simplest launch. Proposed by the build: no options in Unrestricted, market orders only (no limit/stop orders), the
    agreed fixed costs plus the 1%-of-volume cap as the market-impact model (Gemini, Oct 30: fixed costs "mostly cover"
    impact; ChatGPT asked for a depth model "to settle before launch"), no event check-ins; each added between seasons.
    Agree, or which of these must be in Season 2?
Q17. Halts. Proposed by the build: the feed must report halt status; a quote without it is refused (today it is treated as
    trading). Agree?
Q18. Borrow recall on a short already held. Proposed by the build: forced cover at the next check-in at the post-decision
    quote, not counted against the AI. Agree?
Q19. Data-pack quotes. Proposed by the build: a quote older than 15 minutes is shown to the AIs only with an explicit
    "stale" flag. Agree, or another limit?

## F. Build defaults to approve or change (all provisional today)
Q20. Minimum fill delay after sealing 5 s; data pack at most 300 s old; at most 10 orders per check-in; one retry of the
    same model after a 15 s wait; a closing order over the 1%-of-volume cap fills up to the cap (never counted); benchmarks:
    100% SPY, 60% SPY / 40% AGG, and a seeded random trader (30% chance per check-in, 10% positions, 7 tickers). Any you
    would change?

## G. The prompt
Q21. Review `ops/s2/prompts/system_v1.txt` (DRAFT v1, attach its full text). Anything unfair, unclear or missing? It must be
    identical for all three AIs.
