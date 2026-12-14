# Dashboard

How `market-regime-dashboard` turns the published signal into one page a
portfolio manager can read: today's label per market, the price history shaded by
past labels, the sleeves ranked by expected excess return, the sleeve-by-regime
matrix, and MARK-4's latest scorecard. It implements all five bullets of §3
"Dashboard (MARK-6)" in
[`specs/v1-scope-and-regime-taxonomy.md`](specs/v1-scope-and-regime-taxonomy.md).

## Usage

```sh
uv run market-regime-signal --data-dir data/raw/v04 --out-dir output
uv run market-regime-dashboard --out-dir output
# then open output/dashboard.html
```

The daily wrapper runs it as its last step, so a normal night leaves a current
page beside the current files. It reads `latest.json`, `history.csv` and the
scorecard (below) and writes `dashboard.html`; it reads no store and fits no
model, so it takes seconds. `--as-of YYYY-MM-DD` renders an earlier published
session from the same history, which is how a past view can be rehearsed;
`--lock-timeout` bounds the wait for the publisher's lock.

## Publishing to the site

After the one-time verification marker is on `main`, the daily run publishes the
rendered page to <https://t2o2.github.io/rsi-market-regime/dashboard.html> with
one command after `scripts/daily-signal.sh`:

```sh
uv run market-regime-publish-site --out-dir output
```

The command checks `verification/block-20210104-20261211.json` on
`origin/main` and refuses to publish without a valid completion marker, naming
the file. It commits only `output/dashboard.html` (the allow-list refuses the
store, the gold export, `verification/` reports and the other output files) to
the long-lived `site-data` branch under the public identity
`t2o2 <12048557+t2o2@users.noreply.github.com>`, and pushes to the configured
`origin` remote (the Mac's SSH remote; no GitHub token is stored there).
`.github/workflows/pages.yml` builds the site from `main`'s docs plus
`site-data`'s dashboard page on a push to either branch or by hand, and the
build hook checks the same marker. The site shows labels and prices; the
verification report and its results never appear on a page or in the published
branch. The `site-data` branch is long-lived and is not deleted after merge.

A replay shows what **that session** published: for each market, its newest row
at or before the date, however a later run treated that market. A market
published on a session and withheld the next day still appears, with its own
row, when its session is replayed; a market with no row by then says so. The
last run's withholding reasons and notes are not carried back, and a scorecard
written after the replayed session is withheld, because each describes a later
run. A replay reads the sleeve release the same way, from the sleeve history's
rows at or before the session, never from the newest `latest_sleeves.json`.
A replay filters on `as_of_date`, not on `published_at`: it reproduces the
*labels* a session carried, and a backfilled model version holds rows that were
not in the files on that day (the output contract's `published_at` is the
backfill's stamp, not a claim of same-day publication).

## What the page shows

**The market table** is one row per market in the v1 universe: label, confidence,
the model-implied 1-month log return with its `p10`/`p90` band, the
historical-by-regime estimate with its window count, and days in the current
regime. An ambiguous label (`confidence < 0.5`) is tagged. An estimate is greyed
out and tagged `unvalidated` while `forecast_validated` is false, which is the
scope spec's rule for a failed C1 and the same display as before MARK-4 has
scored it.

**A withheld or unpublished market is a row, not a gap.** A market the last run
withheld keeps its row and shows the run's reason. A market that is in neither `records` nor
`withheld` — a `--markets US_EQ` run, say — says "not published". Nothing is
borrowed from an older session to fill a live row. A row whose own `as_of_date`
trails the session, which a sparse feed such as Brent produces on a UK holiday,
is tagged "last print" so it is not read as that day's close.

**The sleeve table** ranks one row per sleeve by expected excess return over SPY
for today's `US_EQ` label, with equal estimates broken by ticker. A row carries
both estimates — absolute total return and excess over SPY — their empirical
`p10`/`p90` bands, the matured sample (`n`, and how many of those windows are
disjoint), and the sleeve's C5 verdict from the MARK-4 scorecard the row was
published with. A sleeve with no estimate cannot be ranked, so it sits at the
bottom with its `estimate_status` and what that status means: `PRE_INCEPTION` had
not launched, `INACTIVE` had stopped trading, `INSUFFICIENT_HISTORY` has fewer
than 30 matured windows or five disjoint ones, and `INPUT_UNAVAILABLE` lost the
sleeve's or SPY's same-session close. A numeric estimate whose C5 verdict is not
a pass stays visible and is greyed out with a tag, which is the owner's §6 Q8
ruling recorded for MARK-16: display it, do not suppress it.

**The sleeve-by-regime matrix** shows the same sleeves against all three `US_EQ`
regimes, with today's column highlighted, twice: once for expected excess return
and once for expected absolute return. Each cell carries its estimate, band and
sample, because the matrix is where a reader compares columns; an unavailable
cell is an explicit blank with its status rather than a zero or an empty space.

**The sleeve files are one release with their `US_EQ` row.** The cells were
conditioned on the published label of their own session (§3 "Sleeve return
expectation"), so the page checks the dates before showing them. A
`latest_sleeves.json` whose session is not the session of the `US_EQ` row beside
it is suppressed, and the reason names both dates; so is a file whose
`current_regime` disagrees with that row. An empty array — the publisher's
withheld view — is shown with the note the run wrote, never as a table of
zeros. The page never pairs a label with cells that were conditioned on another.

**The history panels** draw each market's published `close` history with a
ribbon underneath in the colour of the label that was published for that session.
Contiguous sessions with the same label are one run, so a change of colour is a
change of published label. `UST10Y` has no price line: its input is a derived
daily return, so spec §3 publishes `close` as null, and the panel says so rather
than plotting the return as if it were a level.

**The scorecard** is MARK-4's, rendered from the file it wrote: the verdict, the
scored-criteria counts, one row per section, the C1–C3 rows per market with their
reasons, and every failing or unavailable criterion. That keeps a market's
`forecast_validated` and the test behind it on the same page. The C5 verdicts the
sleeve rows carry come from a matching scorecard too, frozen into each row when it
was published, so the table and the report cannot disagree about a sleeve either.

**Freshness is the page's job, not the reader's.** If the newest published
session is behind the last completed NYSE session, a banner says how many
sessions behind it is and to check the daily log. A publication dated after the
last completed session is refused, because a signal cannot describe a session
that has not finished.

## What it reads, and what it refuses

| Input | Meaning |
|---|---|
| `latest.json` | the pointer: which session, which model version, which records, what was withheld |
| `history.csv` | the authoritative published history; the charts and every table row come from it |
| `latest_sleeves.json` | the sleeve release: forty-five cells for one session, or `[]` when the run withheld the view |
| `sleeve_history.csv` | the sleeve rows already published; a `--as-of` replay rebuilds that session's release from it |
| `reports/mark-4/scorecard.json` | MARK-4's latest scorecard, committed to the repo; `--scorecard` points elsewhere |

The page reads history rows **only** for the `model_version` `latest.json` names,
which is the output contract's rule for a current view: after a new version, the
old rows stay in `history.csv` and stay out of the page. Every `latest.json`
record is then checked against its `(as_of_date, market, model_version)` row. If
the two disagree, or a record is missing from the history, the run stops: the
pointer and the row are one publication, and a page that silently chose one would
invent a third.

It fails loudly, writing no page, on: a missing or unreadable publication; an
unknown `schema_version`; schema drift in either file or in the scorecard; a
sleeve file that is not the contract's shape, a release that is not the
forty-five planned cells, or a sleeve history row that does not parse; a record
with no history row; a record that is both published and withheld; a market
published after the completed-session cutoff; a missing scorecard. The page is
written through a temporary file and an atomic rename under the publisher's own
`history.lock`, so it is never rendered from a half-written pair of files and
never left half-written itself.

The output is one self-contained HTML file: inline CSS, inline SVG, no
JavaScript, no external asset. It opens from a laptop with no network, and
nothing on it is fetched when it is opened. Text taken from the files is escaped,
so a withheld reason cannot inject markup.

## What it does not do

- **No sleeve verdict of its own.** It prints the `validation_status` each sleeve
  row was published with, which is MARK-4's C5 verdict frozen into the row. It
  does not re-score C5, and it does not turn a later scorecard into a later
  display: a published row keeps the verdict it was read with.
- **No hosting of its own.** The page is written into the same gitignored
  `output/` directory as the files, on the machine that runs the job (scope
  spec §6 Q5). Publication to the public Pages site is a separate, marker-gated
  step (`market-regime-publish-site`); see "Publishing to the site" above.
- **No history of views.** A night's page is replaced by the next night's. The
  record of what was shown is `history.csv`, not the old HTML; `--as-of` rebuilds
  a past session from it.
- **No tuning.** The page reports the scorecard as MARK-4 wrote it. It does not
  recompute a statistic or re-derive a label, so it cannot disagree with the
  files it reads, and it cannot make a failure look smaller.
