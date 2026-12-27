# Season change-over checklist (accepted Dec 16, 2026; see ops/review/SOCIAL_S1_COMPLETE_DEC16.md)

Use this at every season boundary: when a season ends, and before the next one starts. Nothing on this list is done by a bot. The account
items are done by hand by the owner (or the helper). The code items are changed only after the owner sets the next season's dates.
Season 1 records, timestamps, quotes, launch posts and disclaimers are never edited. A change-over adds new things. It doesn't rewrite the old ones.

## 1. Accounts (by hand; screenshot before, check logged out after, on a phone and a computer)
| Surface | What to change | Source in the repo |
|---|---|---|
| X banner | "Live" vs "complete" state | not in the repo |
| X bio | Season and dates; keep pretend money, no deposits | `ops/social_plan.md` (Bio), drafts in the Dec 16 review |
| X pin | The pin points at the current season; the old pin stays up unpinned | `ops/src/x_sent.json` for post IDs |
| YouTube banner | Season line (`SEASON_LINE`) | `ops/yt_channel_art.py` → `social/yt/channel/banner.png` |
| YouTube description | Season, dates, how often Shorts come | `social/yt/channel/description.txt` (update after it's live) |
| Instagram bio, pinned posts | Must keep "pretend money · real prices · no deposits" | `ops/social_plan.md` (Instagram) |
| Telegram pins | The pinned poll "who wins on Nov 28?" and the welcome message under it | `ops/telegram.py` (the poll) |
| Discord pins | The pinned how-to and the welcome | `ops/discord_howto.py`, `ops/discord_bot.py` |
| Profile pictures (all channels) | Match the owner's Dec 27 logo (`brand/` on main from `90208f5`); the YouTube avatar and banner files still show an older one | `brand/logo.png` → `ops/yt_channel_art.py` |
| Email banner | Dates line | `ops/yt_channel_art.py` (`email_banner`) → `email/banner.png` |

Each profile must still show, somewhere: pretend money, no deposits, not advice, and "Not affiliated with Papertrade (papertrade.xyz)".

## 2. The site
- The ended state (finale banner, "Season 1 is over" lines) and the next season's start. That's website work: coordinate with the session
  working on the site, and don't change it from a social change.
- Copy that names the next season's line-up or dates must follow `ops/SEASON2.md`. Since Dec 16 it's the same three AIs, Feb 8 to
  Apr 2, 2027, but as of Dec 27 the site still says the line-up and dates "come before the launch". Announce on the site and on socials
  together, when the owner says so.

## 3. Hard-coded Season 1 end dates (Nov 28, 2026)
Season 2's dates (decided Dec 16): dry run Mon Feb 1 to Fri Feb 5, Draft Day Feb 6–7, season Mon Feb 8 to Fri Apr 2, 2027. US markets
are closed Feb 15 and Mar 26. Open question for the owner: do the daily cards and Shorts post during the dry run, or only from Feb 8?
Change the stops only when the Season 2 runner exists and has passed the golden tests. Season 1's data must keep its own dates.

These stops keep anything from posting after the finish. **Don't remove or loosen them.** For Season 2, replace them with the new
season's dates (ideally one shared setting) only after the owner sets the dates, and test as in section 4.
- Story Shorts and daily Shorts: `ops/metricool.py` (`daily`, `story`: `today > date(2026, 11, 28)`; `RACE_START`).
- Daily cards on X and Telegram: `ops/daycards.py` (`RACE_END`, `START_DAY, DAYS = …, 32`; `slate`, `preview`, `weekly`).
- Instagram: `ops/social.py` (`RACE_END`).
- Watchdog, runner, views and tests: `ops/watchdog.py`, `ops/rivals.py`, `ops/model_views.py`, `ops/s2test.py` (`RACE_END` / `END`).
- Site build: `ops/build_site.py` (several `datetime(2026, 11, 28, 21, 0, …)`), `ops/finale.js` (`START`, `END`, `UNTIL`, `LIVELY_UNTIL`).
- Fixed text with Season 1 dates in generated media: `ops/story_short.py` (the description says "Oct 28 to Nov 28, 2026"),
  `ops/yt_channel_art.py`, and others. To list them all: `grep -ln "2026, 11, 28\|2026-11-28\|Nov 28" ops/*.py ops/*.js`.

## 4. Testing a change-over safely (no posting)
- Use a copy of the repo with no git remote, no posting secrets, and the network proxy pointed at a dead address. Use a dummy
  `METRICOOL_TOKEN` only to get past the "token missing" check.
- Test once with a finished-season date and once with a running-season date.
  - `daycards.py` takes `PT_NOW=<ISO time>` together with `FORCE=1 DRY=1`.
  - `metricool.py` reads the clock, so a running-season test needs the date changed in the test copy only.
- Expected results:
  - Finished season: "Season 1 is over; nothing to post" / "the race is over".
  - Running season: a dry-run card or render, never a post.
- Generated pictures: render into a temporary folder (`yt_channel_art.py <tmp> --channel-only`) and compare with the committed file
  before replacing it.
- Cards are shared across channels: `sharecard` is used by daycards (X, Telegram) and social.py (Instagram). Check a card change against
  renders for all of them. There's no offline test harness for these yet (a known gap).
