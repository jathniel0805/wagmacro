# wagmacro

A daily fundamental bias board for seven currencies — USD, EUR, GBP, JPY,
AUD, CAD, NZD — each scored −9 to +9.

The board is rebuilt every weekday by GitHub Actions and published to
GitHub Pages. Nothing has to be running locally for it to update.

## How a score is built

Three components, each scored −3 to +3, summed:

| Component | Input | Why |
|---|---|---|
| **Rates** | 2y government yield differential, plus its 20-day change | The policy-path proxy. Level is the carry; the change is the repricing, and spot responds to repricing. |
| **Positioning** | CFTC leveraged-fund net position as a share of open interest | Where the fast money sits. Normalised by open interest so a growing market doesn't inflate the reading. |
| **Calendar** | Scheduled high/medium-impact releases, surprise vs forecast | What is about to move it. |

USD carries a `DERIVED` flag. The CFTC publishes currency futures quoted
*against* the dollar, so there is no USD contract to read; its positioning
is the open-interest-weighted inverse of the other six. This is shown on
the board rather than hidden.

A component with no data **scores zero and says so**. It does not score
zero and read as a neutral market.

## Layout

```
wagmacro/
  core/      types + every threshold in one config file
  ingest/    transport, cot, calendar, yields — fetch and parse, never score
  model/     scorers + aggregate — pure functions, no I/O
  store/     JSON archive of each day's board
  explain/   plain-language cards: why, this week's events, what to watch
  render/    viewmodel -> html; the view model holds every decision
  tests/     model, yield adapters and the plain-language layer
tools/       one-off investigation scripts
history/     one JSON file per day, committed by the daily workflow
```

The seam that matters: `model/` is pure functions over parsed readings.
Sources, storage and presentation can each be replaced without touching
the scoring logic. That is what makes a subscription version a change of
deployment rather than a rewrite.

## The currency cards

Each currency gets a card that reads top to bottom:

* **Bottom line** — the bias in one sentence.
* **Why** — rates, hedge-fund positioning and the week's calendar, each
  as cause → effect in plain words. Every sentence is built from the
  same numbers as the score; nothing is written from outside commentary.
* **This week** — high and medium impact releases in Manila time, with
  the usual reaction to an above- or below-forecast print. From Saturday
  the board shows **next week** instead.
* **Results** — once a release is out, its actual appears beside the
  forecast with a verdict: *beat*, *missed* or *in line*. Actuals come
  from an unofficial feed (biquote.io), marked `*`, shown only — never
  scored. A beat or miss is called only when the gap is clear (CPI 0.2,
  PMI 1.0, NFP 50K …), so a small error in that feed cannot flip it.
  An hourly refresh, 15:17–04:17 Manila on weekdays, fills them in.
* **Watch before trading** — rate decisions, high-impact releases, what
  could break the bias, conflicting signals, crowded positioning and
  stale or missing data.
* **Score detail** — the three component scores, folded away.

The event reactions come from a reviewed table in `explain/guide.py`.
It must agree with the scorer's direction table; a test enforces that.
An event the table does not recognise gets no reaction line rather than
a guessed one.

## Keeping it on time

The build is started only from outside, plus by hand. cron-job.org
calls GitHub's workflow-dispatch API at exact Manila times: `mode=board`
at 07:47 Mon–Sat (archived) and `mode=refresh` at :17 past 00–04 and
15–23 Mon–Sat (never archived). The key it uses is a fine-grained token
limited to this repository with **Actions: read and write** only.

GitHub's own schedule was removed on 4 Dec 2026. It failed both ways:
from 30 Nov it did not fire at all, and when it returned its runs landed
up to about 20 hours late, still saving boards — which can replace the
morning snapshot in the archive with a night one.

Two guards stop a bad day from going unnoticed:

* A board is **live** only if the CFTC file and the calendar file both
  actually downloaded. Each download is retried once on a hiccup.
* Every page carries the time by which the next morning board was due.
  If a reader opens it after that, a red **OUT OF DATE** banner says so.

## Running it

```bash
# live
python -m wagmacro.cli --out site/index.html --history-dir history

# the bundled illustrative dataset — every number invented, loudly labelled
python -m wagmacro.cli --sample --out site/index.html

# tests
python -m unittest wagmacro.tests.test_model
```

No third-party dependencies. Standard library only.

## Known gaps

These are open, recorded here so nobody mistakes them for bugs.

**1. The 2y yield series are unverified.** `ingest/yields.py` has
`SERIES_VERIFIED = False`, and `from_fred()` refuses to run until someone
confirms each series really is a 2-year government yield. Until then the
Rates component scores 0 across the board and the dashboard says so.
Run the **Verify yield sources** workflow (Actions tab) to find out what
the candidate series actually are.

A wrong series ID would produce a plausible wrong yield differential in
the most heavily weighted component. Scoring nothing is the safer failure.

**2. The calendar feed carries no `actual` values.** It ships forecast and
previous only, so the Calendar component currently measures *expectation
drift*, not surprise. `EventReading.actual` is the hook for a feed that
carries it.

**3. The ±5 STRONG threshold is a starting guess.** Three components that
must all agree strongly to clear ±5 may mean the band almost never fires —
the sample board peaks at +4. `history/` exists so the threshold can be
refitted against real spread after a few weeks. Old boards keep the
methodology version that produced them, so history is never silently
restated.

## Scheduling

The run times live in cron-job.org, not in this repository (see
"Keeping it on time"). To move the morning board, change the
**wagmacro morning** job there; its time zone is set to Asia/Manila.
`.github/workflows/daily.yml` has no schedule of its own — it runs only
when dispatched.
