# BhuMe Boundary Take-Home: Starter Kit

The official plot outlines in Maharashtra's land records sit metres off the real fields (an
artifact of how old paper maps were georeferenced onto satellite imagery). **Your job: for each
plot, return your best estimate of its true on-the-ground boundary, plus a confidence, and flag
the ones you can't place.**

Read the problem in full at the site's **Understand** and **The task** pages first. This kit just
removes the plumbing so you start at the interesting part.

## What this kit does (and doesn't)

It hands you the geospatial plumbing we are **not** assessing, so your hours go to the actual
problem. Each piece, and why it's here:

- **`load(village)`** — plots, imagery, boundary hints and example truths as one object, CRS sorted
  out. *Why: so you're not wiring up a GeoTIFF reader, a GeoJSON reader, and CRS handling before you
  can even look at a plot.*
- **`patch_for_plot(src, geom)`** — the RGB pixels under a plot. *Why: cropping a georeferenced
  raster to a polygon (the window + affine-transform math) is fiddly and isn't what we're testing.*
- **`lonlat_to_pixel` / `pixel_to_lonlat`** — convert between map coordinates and image pixels.
  *Why: the plots are lon/lat (EPSG:4326) but the imagery is web-mercator (EPSG:3857); mixing them
  up silently misaligns everything, and debugging that is a time sink, not a signal.*
- **`score(preds, village)`** — the exact accuracy + calibration + restraint metrics we grade on,
  run against the public example truths. *Why: a real feedback loop, you iterate against the same
  numbers we'll compute.*
- **`write_predictions(path, gdf)`** — emit a contract-valid `predictions.geojson`. *Why: so a
  schema slip never sinks an otherwise-good submission.*
- **`global_median_shift(village)`** — a deliberately naive baseline and a worked load→score loop.
  *Why: a floor to beat, and ~15 lines showing the whole cycle so you start at the interesting part.*

What it deliberately does **not** do: correct a plot for you. There's no align/snap/solve. The
method (how you find the true boundary, how you decide your confidence) is the whole point.

**Use any AI tools you like.** We expect it. We're assessing how you direct them, not whether you
typed every line. The plumbing above is exactly the kind of thing to let an LLM handle; the
judgment (which edge is right, what your confidence should mean, which records to trust) is not.

## Setup

This kit uses [uv](https://docs.astral.sh/uv/). Install it once
([instructions](https://docs.astral.sh/uv/getting-started/installation/)), then:

```bash
uv sync
```

That reads `pyproject.toml` / `uv.lock`, picks Python 3.12, and installs everything (geopandas,
rasterio, shapely, numpy, scipy, pillow) into a local `.venv`. The rasterio and geopandas wheels
bundle GDAL, so there's no system GDAL to install. Prefix commands with `uv run` (below) and you
never have to activate the venv yourself.

## Get the data

Download a village bundle from the site's **Get started** page and unzip it into `data/`:

```
data/
  34855_vadnerbhairav_chandavad_nashik/
    input.geojson         # the plots you transform (official, shifted)
    imagery.tif           # georeferenced satellite mosaic, your primary signal
    boundaries.tif        # rough, optional auto-detected field hints
    example_truths.geojson# a few hand-aligned truths, for self-scoring
```

## Run the worked example

```bash
uv run quickstart.py data/34855_vadnerbhairav_chandavad_nashik
```

You'll see the baseline's score, e.g.:

```
accuracy:    median IoU pred=0.71 vs official=0.61  (improvement=+0.11, improved 1.00)
calibration: Spearman(conf,IoU)=— · AUC=—   (flat confidence → no signal; this is the bar to clear)
```

Then make it better. A few directions (yours to choose, ignore, or replace):

- The error is mostly a coherent offset, but not entirely. What's left after a global shift?
- The imagery shows the real field edges. The boundary hints pre-detect some of them (roughly,
  and only where they're visible). How do you use the image where the hints are thin?
- Your confidence is scored. What makes a plot's correction trustworthy vs. a guess?
- Some plots can't be placed. Flagging them is a correct answer.

## Scoring notes

`score()` mirrors the objective (L1) half of grading: IoU vs the truth, improvement over the
official position, confidence calibration (does high confidence mean high accuracy?), and restraint
(don't move already-correct plots). It runs over the **public example truths only** — a handful — so
treat its output as a **rough directional check, not a grade**. Calibration in particular needs more
plots than this to mean much (and restraint shows nothing here: the public sample has no
already-correct control plots), so reason about what your confidence *should* represent rather than
maximizing the number on this sample. Your real grade uses a larger hidden set, so don't overfit to
these few. The contract spec is in `CONTRACT.md`.

## Confidence calibration: malatavadi

`bronze_pipeline.py`'s confidence formula is per-village. This section covers malatavadi; the
next section covers vadnerbhairav. Both are written to the same standard: numbers first, known
gaps stated plainly rather than smoothed over.

**Malatavadi's corrected verdicts are floor-gated only** (`d_best < 2.0m` AND
`near_best_frac < 0.90`, FIX 3) — no area or other secondary signal drives a correction in this
village. Four candidate signals were tested for the non-floor case and all came back weak:
the calibrated z-sharpness formula itself (AUC 0.538), the plot's own `map_area_sqm` (AUC 0.558),
coarse-vs-full grid agreement (AUC 0.559), and split-half outline agreement (AUC 0.363 — *below*
chance). None cleared a meaningful margin, so malatavadi's non-floor confidence stays the original
`quality x z-sharpness` value, kept for relative ranking among flagged plots only, not as a second
correction trigger.

**Known, disclosed precision gap**: on the 99-trial synthetic drift-pool set, malatavadi's floor
mechanism produced 5 corrected plots, of which **3 were false positives (60% false-positive rate)**
against the planted ground truth:
```
malatavadi/2134:  d_best=1.98m  IoU=0.000  conf=0.517
malatavadi/303:   d_best=1.05m  IoU=0.409  conf=0.704
malatavadi/31/20: d_best=2.06m  IoU=0.391  conf=0.503
```
This exact result — same 5 corrected, same 3 false positives, same plots, same confidences —
reproduced identically across every revalidation round in this process (the original synthetic
validation, the per-village-split revalidation, and the quality-gate sweep). It is not a fluke of
one run; it is a stable property of the floor mechanism on this village's data.

This is a **known limitation, stated plainly, not silently accepted**: malatavadi's correction
mechanism has a real precision gap that time did not allow closing. A village-specific rescue
signal (beyond area, coarse-agreement, and split-half-agreement — all tested and rejected above)
was not exhausted given time constraints; that is the concrete area future work would target.

**The 3 example truths (1177, 1763, 1966)** all currently flag, for two distinct, previously
investigated reasons — not one shared cause, and not a threshold issue for most of them:
- **1177 and 1763**: the search locks onto the wrong candidate location entirely (found offset
  19.7m and 25.9m away from the actual required correction, respectively). `boundaries.tif`
  doesn't appear to carry a usable signal near the true location for these two — no confidence
  threshold adjustment fixes a search that already converged on the wrong point.
- **1966**: a genuinely close near-miss — found offset only 3.9m from the required correction,
  with `d_best=2.76m`, just above the 2.0m floor. This is a marginal floor-threshold case,
  distinct from 1177/1763's wrong-candidate failure.

Both failure modes were investigated earlier in this process and knowingly not pursued further
given time constraints.

*Note on calibration*: malatavadi's live Scorecard shows `Spearman(conf,IoU)` and
`AUC(confidence vs accurate)` as `None`, because it has **0 corrected example truths** — neither
statistic is a meaningful computation at n=0, not a null or failed result. Unlike vadnerbhairav,
there also isn't a synthetic-scale substitute number for the floor mechanism specifically, since a
floor-triggered confidence is just `quality` (derived from `d_best`) itself, not a separately
calibrated score to validate.

## Confidence calibration: vadnerbhairav

vadnerbhairav uses a normalized `map_area_sqm` score in its non-floor confidence instead of
z-sharpness, since z-sharpness tested near chance there (AUC 0.474) while area did not. This
section documents how that area-weighted term was tested and gated, in the numbers, not the
narrative.

**Synthetic accuracy test** (drift-pool set: 100 real plots given a known planted offset drawn
from the real 9-truth + diagnostic drift distribution, then re-searched): the unconditional
`0.85*area_score + 0.15*quality` formula reached **AUC 0.809** (confidence vs. recovered-match
accuracy) — the strongest signal found for this village, well above the z-sharpness formula's
0.474 and the multiplicative `quality*area_score` form's 0.53.

**Synthetic restraint test** (zero-offset set: 100 real plots at their true, already-correct
position — no correction needed at all): the same unconditional formula produced a **37.4%
false-shift rate** — over a third of already-correct plots got moved, because a sufficiently
large plot could clear `CONF_THRESHOLD` from `area_score` alone regardless of match quality
(36 of 37 failures were area-driven, not floor-driven). A full production run under this formula
confirmed it at scale: 899/2343 (38.4%) of vadnerbhairav plots were marked "corrected."

**Threshold sweep** — gated area's contribution behind `d_best < gate` (else confidence falls
back to `quality` alone), swept at physically meaningful multiples of `TAU_M` (quality's own
characteristic decay length, 3.0m): 1.5m, 3.0m, 4.5m, 6.0m, 7.5m, 9.0m, 12.0m, 15.0m, and
unconditional (no gate). Result, on both synthetic sets:

```
gate_m   x·TAU   drift_pool_AUC   drift_pool_corrected   restraint_false_shift%   restraint_corrected
  1.5     0.50       0.465                 2                     2.02%                   2
  3.0     1.00       0.465                 4                     1.01%                   1
  4.5     1.50       0.467                 7                     6.06%                   6
  6.0     2.00       0.470                12                     9.09%                   9
  7.5     2.50       0.491                17                    15.15%                  15
  9.0     3.00       0.548                22                    18.18%                  18
 12.0     4.00       0.590                25                    23.23%                  23
 15.0     5.00       0.643                31                    27.27%                  27
  inf      inf        0.809                40                    37.37%                  37
```

**No accuracy/restraint knee exists in this range.** Both AUC and the false-shift rate climb
together across the whole swept range, and the single largest jump in both metrics is the last
step — removing the gate entirely — not a saturating curve. Below 9m, AUC sits at 0.465–0.491,
indistinguishable from (or below) chance, while the false-shift rate still climbs from 2% to 15%
— so any gate under 9m pays a real restraint cost for no demonstrated accuracy benefit. Above 9m
it's a continuous, non-diminishing tradeoff between two real metrics with no data-driven stopping
point.

**Decision: gated at `TAU_M = 3.0m`.** Given restraint is the most heavily weighted metric in
this assessment's own scoring description, and no gate in the tested range delivers accuracy
gains without a proportional restraint cost, the choice was to prioritize restraint over recall.
In practice this reduces vadnerbhairav to near-floor-only behavior on the synthetic sets:
**corrected=4/100 on the drift-pool set (AUC 0.465), false-shift=1/99 (1.01%) on the zero-offset
set — and that one remaining failure is floor-driven, not area-driven, i.e. zero area-driven false
shifts at this gate.** This is a deliberate choice, not a ceiling the method failed to clear — the
wider-gate versions were built, measured, and rejected on the numbers above.

*Note on calibration*: vadnerbhairav's live Scorecard also shows `Spearman(conf,IoU)` and
`AUC(confidence vs accurate)` as `None`, because it has only **2 corrected example truths** (1145,
1710) — too few for either statistic to be a meaningful computation, not a null or failed result.
The synthetic sets above (100 trials each) are what actually validate this village's calibration;
the live Scorecard's public-truth sample is too small to add anything beyond what's already shown
there.
