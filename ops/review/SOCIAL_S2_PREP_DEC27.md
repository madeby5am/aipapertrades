# Social accounts before Season 2: choices for the owner (Dec 27, 2026)

This updates `ops/review/SOCIAL_S1_COMPLETE_DEC16.md`. **Nothing is posted, uploaded or changed on a live account.** Each change below is
made by hand after the owner picks.

## What changed since Dec 16 (checked against main `67c757e5`)
- **Decided by the owner on Dec 16 (`ops/SEASON2.md`):**
  - Season 2 is the same three AIs.
  - Dry run Feb 1–5, Draft Day Feb 6–7, season Mon Feb 8 to Fri Apr 2, 2027.
  - Budget cap US$600.
  - Season 1's race runner and the prompt text it builds are MIT (see `LICENSE` part 1). Season 2's runner isn't written yet.
- **Not public yet:** the site's Season 2 line still says "The line-up, dates and exact rules come before the launch" (agreed 3 minutes
  before the decisions). Socials shouldn't announce the dates before the site does, or without the owner's go-ahead.
- **The project's GitHub home** is now `madebysm/aipapertrades` (main, Dec 22). Any social link to the code should use that address.

## Choice 1: announce Season 2's dates now, or wait?
- **Wait (recommended until the site says it too):** use the "in preparation" options below.
- **Announce:** use the "Feb 8" options. The site's Season 2 line has to change at the same time; that's for the site session.

## Choice 2: X bio (pick one; copy the current bio first; limit 160 characters)
- **A, Season 1 complete (150):** `Claude vs Gemini vs ChatGPT. Pretend money, real prices, no deposits. Season 1 (Oct 28 to Nov 28, 2026) is complete. Every trade and reason is public.`
- **B, in preparation (153):** `Claude vs Gemini vs ChatGPT. Pretend money, real prices, no deposits. Season 1 is complete; Season 2 is in preparation. Every trade and reason is public.`
- **C, with dates (150; only if announcing):** `Claude vs Gemini vs ChatGPT. Pretend money, real prices, no deposits. Season 1 is complete; Season 2 runs Feb 8 to Apr 2, 2027. Every trade is public.`

## Choice 3: X pin (unchanged from Dec 16)
- Pin the Nov 29 finale post (`2126885247937589337`), if it's still up. Leave the launch thread up, unpinned.
- Put the papertrade.xyz note in a reply under it (recommended):
  `Not affiliated with Papertrade (papertrade.xyz), Anthropic, Google or OpenAI. Pretend money, no deposits, not financial advice. Every Season 1 trade: papertrades.ai`
- When Season 2's dates are announced, that announcement becomes the pin.

## Choice 4: X banner
- Still unknown: what "LIVE" on it means. It isn't in the repo. Send the current image if you want a new version drawn.
- Wait for the new logo before making one (see Branding).

## Choice 5: YouTube description
Use the Dec 16 draft, with the line "Season 2 is being planned." replaced by one of these:
- **In preparation:** `Season 2, with the same three AIs, is in preparation.`
- **Announcing:** `Season 2 runs Feb 8 to Apr 2, 2027, with the same three AIs.`
Also decide whether to keep the Season 1 final figures line.

## Choice 6: YouTube banner bottom line (all fit the safe area, measured)
- `Season 1 · Oct 28 – Nov 28, 2026 · Complete`: the current draft in `ops/yt_channel_art.py` (`SEASON_LINE`).
- `Season 1 complete · Season 2 in preparation`
- `Season 1 complete · Season 2 starts Feb 8, 2027`: only if announcing.

## Logo: decided (owner, Dec 27)
- **The chosen logo for all social artwork is the owner's Dec 27 logo:** shaded red, blue and white robots under a green zig-zag arrow,
  with PAPERTRADES.AI below. It was pushed to `madebysm/aipapertrades` main in `90208f5` and `95c7eba` ("New PaperTrades.AI logo"; source
  `ops/logo/owner-dec27.png`, sizes made by `ops/logo_v6.py`).
- That commit regenerated `brand/logo.png`, `brand/logo-circle-512.png` and the other `brand/` sizes, which the social art reads.
  **It didn't regenerate `social/yt/channel/avatar.png` or `banner.png`.** Those still show an older logo (the Nov glowing version).
- This branch was cut before that commit, so its `brand/` files are still the older ones. Render only from a checkout that has `90208f5`.

## Asset work left (all by hand or after the owner's picks; nothing uploaded)
1. YouTube avatar and banner: once the banner line is picked (Choice 6), set `SEASON_LINE` and run
   `python3 ops/yt_channel_art.py social/yt/channel --channel-only` on a checkout with the new logo. Check the safe area, commit, and the
   owner uploads both by hand. Save the current ones first.
2. X banner: not in the repo. Redraw with the new logo once Choice 4 is settled.
3. Profile pictures on X, Instagram, Telegram and Discord: compare each with the new `brand/logo.png` and replace by hand where they differ.
4. Story Short covers (`ops/story_short.py`) read `brand/logo-circle-512.png`, so they pick up the new logo with no change. Confirm with a
   test render before Season 2 Shorts start.
5. Shared cards (`sharecard`, daycards, Instagram cards) and `email/banner.png`: check each that draws a logo against the new files, with
   before and after renders, and no posting.
6. The site-loading work is separate and isn't touched here.

## Not changed (still deferred or held)
- The posting stops dated Nov 28 stay in place. Season 2's values are proposed in `ops/SEASON_CHANGEOVER.md`, to be changed only when
  the Season 2 runner exists and is tested.
- The Story Short hook fix waits for Season 2 Shorts.
- Instagram stays as it is.
