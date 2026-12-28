# Season 2: conditional timeline (Dec 29, 2026). An estimate, not a promise

Plan on record (owner, Dec 16): rules freeze Jan 18, public dry run Feb 1-5, race Feb 8 to Apr 2, 2027.

Demonstrated (on the branch, tested offline): the runner, sealing, fills, replay, audit integrity and recovery, watchdog
detector, feed contract, status report and fail-closed gates. Not built: everything under "Engineering" below.
Every duration here is an estimate from this work's pace, with one engineering stream.

## Private offline rehearsal
- Fully synthetic (fake models, fixture data): available now (`cli.py dry-run`, `checkin`, `replay`, `status`).
  A scripted multi-day rehearsal: about 1-2 working days.
- With real models and real quotes, private and unscored: about 1-2 weeks AFTER the owner's model choices, keys and
  prices, and permission to read some feed. Needs a feed adapter and a data-pack builder (about one week).

## Public launch: about 5-7 weeks after every blocking decision is made and a usable feed is available
Critical path: (1) owner decisions (ops/S2_DECISION_PACKET.md) -> (2) reviews by Gemini, Claude and GPT-6.3 Astra and the
rules freeze (days) -> (3) the feed: vendor terms and access (largest unknown; outside our control; no vendor approved;
publishing rights unverified) -> (4) engineering, about 3-4 weeks for the simplest scope: feed adapter and pack builder
(~1 week), seal publisher and anchoring (3-5 days), workflow, run time limit and alert sender (3-5 days), live-feed dry run
and a paid smoke test (a few days) -> (5) public dry run (5 trading days, fixed), Draft Day, race.
- Feb 8 is plausible only if the blocking decisions land by about Jan 5-9, a feed with usable terms is in hand by
  mid-January, and the scope is the simplest one (no options, market orders only, no event check-ins). Each week of
  delay on decisions or the feed moves launch by about a week. Options or limit orders add about 1-2 weeks.
  On current information mid-February to March is more likely than Feb 8.

## Assumptions and uncertainty
One engineering stream; no defect that forces a redesign; the reviews raise no rule change needing rework; the chosen feed
provides bid/ask, volume, halts and borrow (a last-price feed supports only the private rehearsal). Dependencies on the
owner: every decision, keys, prepayment, the reviewer. On vendors: feed terms, access and lead time. On the AIs: their
own risk rules. The widest uncertainty is the feed; the second is how quickly decisions and reviews complete.
