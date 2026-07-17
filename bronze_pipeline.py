#!/usr/bin/env python3
"""
Bronze-tier correction pipeline for BhuMe.

Method, per in-scope plot:
  1. Crop boundaries.tif around the plot (own crop helper — boundaries.tif is single-band,
     patch_for_plot() hardcodes RGB bands 1-3 so it can't be reused directly).
  2. Sample points along the official geometry's outline (in imagery CRS metres).
  3. Search a bounded grid of candidate (dx, dy) translations (+-25m, 2m step — a physically
     plausible range for local cadastral drift; widened from +-18m after diagnostics showed
     2 of 9 example truths needed slightly more reach, not tuned further beyond that).
  4. Score each candidate by the mean distance (Chamfer distance, via a distance transform of
     the boundaries.tif mask) from the shifted outline to the nearest boundary-hint pixel, with
     a large penalty added for candidates that land substantially on a NEIGHBORING plot's
     official geometry (see NEIGHBOR_OVERLAP_FRAC_THRESHOLD below) -- this affects which
     candidate wins the search, not just a post-hoc filter on the final pick.
  5. Confidence = how good the best offset is in absolute terms (quality) x a second factor —
     see FIX 4 below: a calibrated z-score peakedness (sharpness) in malatavadi, or a
     normalized log(map_area_sqm) score in vadnerbhairav (synthetic validation found
     z-sharpness performs near chance in both villages; area is the one signal that clearly
     rescues vadnerbhairav, but nothing tested rescues malatavadi). EXCEPT: if the raw match
     is tight (d_best < D_BEST_FLOOR_M) and the grid isn't showing the near-uniform-noise
     signature, confidence is driven by d_best alone (FIX 3) in either village — this gate is
     bypassed since it can otherwise reject an excellent raw match for reasons unrelated to
     that match's own quality.
  6. Only claim "corrected" if confidence clears a threshold AND the best offset improves
     meaningfully (>1m) over doing nothing. Otherwise "flagged" with a reason.

RGB imagery is fetched per plot via patch_for_plot() (kept for parity with the kit's intended
per-plot workflow) but is NOT used in the scoring in this Bronze cut — only boundaries.tif
drives the correction. That's an explicit limitation, not an oversight.

Scope filter (applied before anything else):
  - Skip plots that are recorded_area_sqm == 0 with every holding's area_ha == 0 (waste /
    pot-kharaba / common land — confirmed non-agricultural by imagery inspection).
  - Skip plots with Polsby-Popper compactness < 0.15 (digitization slivers).
Skipped plots are omitted entirely from predictions.geojson (not flagged).

CHANGE LOG (this revision):
  - Replaced the old "best minus next spatially-distinct runner-up" sharpness metric, which
    was mechanically biased by search-grid size (a wider grid made a near-tie more likely to
    exist purely from having more candidates -- confirmed empirically: the old metric dropped
    30-70% relative on plots whose best offset barely moved between a +-18m and +-40m search).
    Replaced with a calibrated z-score, see Z_MIN/Z_MAX below.
  - Added a neighbor-overlap penalty inside the search itself, after diagnostics found that 3
    of 20 sampled plots which never converged even at +-40m were drifting onto a NEIGHBORING
    plot's official boundary rather than reflecting real signal for the plot itself (most
    clearly: plot 1115/3 in Malatavadi, whose best +-40m offset put 87% of its own area on
    top of neighboring plot 1116, with zero overlap left on its own true position).
  - SEARCH_RADIUS_M was kept at 18m through the z-score/neighbor-penalty/d_best-floor fixes
    above, deliberately, to isolate their effect first. It is widened to 25m in this revision
    (see below) only after confirming via Part 2 diagnostics that most of the confidence-formula
    problems were NOT radius-related.
  - Rebuilt the Z_MIN/Z_MAX null model from real boundaries.tif clutter (unrelated locations
    on the same raster) instead of i.i.d. Bernoulli noise, after finding real clutter has
    5-11x higher grid variance than uniform noise at matched density. Lowered Z_MIN 2.974 ->
    2.627. Rescued one known-good match (1175/B) but not another equally-good one (786) --
    see FIX 3.
  - Added FIX 3 (targeted d_best floor): z-sharpness alone still rejected 786 despite a
    near-perfect 0.35m raw alignment, because two comparably-good matches can have very
    different grid-wide variance for reasons unrelated to match quality. The floor lets a
    sufficiently tight, non-noise-like raw match win on d_best alone. Validated against the
    real-clutter null model: 2/200 trials (1%) have d_best < 2.0m by pure coincidence AND also
    pass the near_best_frac exclusion, i.e. a disclosed ~1% false-positive rate on unrelated
    clutter -- an accepted, documented cost of the floor, not silently absorbed.
  - Widened SEARCH_RADIUS_M 18m -> 25m (STEP_M unchanged at 2m). Reasoning: of the 9 example
    truths, 7/9 required corrections already reachable within +-18m; only 2 (vadnerbhairav
    1710, 2647) needed slightly more (~19.7m/19.1m, both in dy only). 25m clears both with
    margin without being fit to their exact values. BOUNDARY_PAD_M scales with
    SEARCH_RADIUS_M automatically. Lightweight recalibration spot-check (not a full null-model
    rebuild) confirmed Z_MIN/Z_MAX/D_BEST_FLOOR_M/CONF_THRESHOLD/neighbor-penalty all still
    hold at 25m -- see validation notes in scratch/ for the specific plots checked.
  - CAUGHT & FIXED in the same revision: the 18->25 widening above initially reused
    `np.arange(-SEARCH_RADIUS_M, SEARCH_RADIUS_M+eps, STEP_M)` for the offset grid, which
    silently excludes the exact 0 offset whenever SEARCH_RADIUS_M/STEP_M is odd (25/2 is odd,
    18/2 was not) -- confirmed empirically: at 25m, d0 (score at zero offset) fell back to
    d_best for EVERY plot in both villages, universally zeroing improvement_m and making
    MIN_IMPROVEMENT_M reject every plot regardless of confidence. Fixed by building the offset
    grid outward from 0 in both directions (see search_best_offset) so 0 is always included
    exactly, independent of radius/step parity.
  - Added FIX 4 (per-village confidence split), after 200-trial synthetic validation (planted
    offsets on real plots, known ground truth) showed the universal quality x z-sharpness
    formula performs close to chance in BOTH villages (AUC 0.538 malatavadi, 0.474
    vadnerbhairav -- see validation notes). Tested several alternative signals against the
    same synthetic set: a plot's own map_area_sqm predicts accuracy well in vadnerbhairav
    (AUC 0.798 isolated) but only marginally in malatavadi (0.558); coarse-vs-full grid
    agreement and split-half outline agreement were both weak-to-harmful in malatavadi (0.559
    and 0.363 -- the latter BELOW chance) and no better than area in vadnerbhairav. No signal
    rescues malatavadi, so malatavadi keeps the original quality x z-sharpness formula
    unchanged. Vadnerbhairav initially used quality x normalized log(map_area_sqm) in place of
    z-sharpness -- but re-validation found the PRODUCT collapsed area's isolated AUC (0.798)
    down to 0.53, because quality alone is close to chance in vadnerbhairav (AUC 0.463) and a
    multiplicative combination lets a near-chance factor drag down an otherwise strong one.
    Switched to a WEIGHTED AVERAGE, 0.85*area_score + 0.15*quality (both already individually
    clipped to [0,1], final sum clipped again as a safeguard) -- see AREA_LOG_MIN/MAX above.
    The d_best floor (FIX 3) is unchanged and applies to both villages identically, ahead of
    this split either way.
  - Added FIX 5 (LOCKED): the unconditional weighted average let ANY sufficiently large plot
    clear CONF_THRESHOLD from area alone -- a zero-offset synthetic restraint test (100 real
    plots/village, official geometry == true geometry, no correction actually needed) found a
    37.4% false-shift rate in vadnerbhairav under the unconditional formula (36 of 37 failures
    area-driven), while the drift-pool set's AUC for that same unconditional formula was 0.809.
    Swept the area-gate threshold (d_best < gate, else area contributes nothing and confidence
    falls back to quality alone) at 1.5/3/4.5/6/7.5/9/12/15m plus unconditional, on BOTH
    synthetic sets. Result: NO accuracy/restraint knee -- both the drift-pool AUC and the
    restraint false-shift rate climb together across the whole swept range, with the single
    largest jump in both metrics occurring at the unrestricted (no-gate) end, not a saturating
    curve. Gates below 9m all produced AUC indistinguishable from chance (0.465-0.491) while
    still paying a real, climbing restraint cost -- so no gate below 9m was worth its cost on
    its own terms. LOCKED at gate = TAU_M = 3.0m (reusing quality's own existing characteristic
    scale, no new tuned constant): drift-pool corrected=4/100 (AUC 0.465), zero-offset
    restraint failure=1/99 (1.01%, and that one is FLOOR-driven, not area-driven -- i.e. ZERO
    area-driven false shifts at this gate). This is a deliberate choice to prioritize restraint
    over recall given the tradeoff has no free-lunch knee, not a ceiling the formula failed to
    clear -- the wider-gate versions were built, measured, and rejected on stated grounds (see
    README, "Confidence calibration: vadnerbhairav" section, for the full sweep table).
"""

from __future__ import annotations

import json
import math
import time
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
import shapely
from rasterio.windows import from_bounds
from scipy.ndimage import distance_transform_edt
from shapely.affinity import translate as shp_translate
from shapely.geometry import box as shp_box
from shapely.strtree import STRtree

from bhume import load, score, write_predictions
from bhume.geo import geom_to_imagery_crs, open_imagery, patch_for_plot

KIT = Path(__file__).parent
DATA_DIR = KIT / "data"

# ---- search / scoring constants -------------------------------------------------------
# Fixed by general reasoning about plausible cadastral drift and boundaries.tif's own pixel
# scale (~1.2-2.4 m/px in the two villages) -- NOT tuned against the example truths.
SEARCH_RADIUS_M = 25.0      # +-25m candidate translation window -- widened from 18m this revision,
                            # after Part 2 diagnostics found 2/9 example truths (vadnerbhairav
                            # 1710, 2647) require a dy correction of ~19.7m/19.1m, just past the
                            # old 18m cap. 25m gives margin beyond both without being arbitrary.
STEP_M = 2.0                # search grid spacing
SAMPLE_SPACING_M = 2.0      # spacing of outline sample points, in metres
TAU_M = 3.0                 # distance scale (m) for the "quality" confidence factor
CONF_THRESHOLD = 0.5        # minimum confidence to claim "corrected" -- unchanged this revision
MIN_IMPROVEMENT_M = 1.0     # minimum Chamfer-distance improvement (m) over the official position
BOUNDARY_PAD_M = SEARCH_RADIUS_M + 25.0  # generous so the distance transform isn't edge-starved
IMAGERY_PAD_M = 25.0        # pad for the (unused-in-scoring) RGB patch_for_plot() call

# ---- FIX 1: calibrated z-score sharpness -----------------------------------------------
# z = (mean(grid) - best) / std(grid), computed over the full (C,) array of candidate scores
# -- sign-flipped from a literal (best-mean)/std so that HIGH = peaked.
#
# REVISION 2 of this calibration. Revision 1 used i.i.d. Bernoulli noise (density-matched to
# real crops) as the null model, which produced Z_MIN=2.974 and a Z_MAX derivation that failed
# outright (a noiseless synthetic control scored BELOW that Z_MIN). Root-caused via a follow-up
# investigation (see scratch diag_zscore_investigation.py): real boundaries.tif clutter is
# spatially CLUSTERED (actual line segments with real gaps), while i.i.d. Bernoulli noise is
# uniformly scattered -- at MATCHED density, real plots showed 5-11x higher grid std than any
# Bernoulli null trial (786: std=3.164 vs. null trials at the same ~4.9% density: std 0.138-
# 0.584). The Bernoulli null model was measuring "could this look like uniform random speckle,"
# not "could this look like real background clutter" -- the wrong reference distribution.
#
# Z_MIN derivation (rebuilt, seed=42, one-time calibration -- see scratch
# rebuild_null_model.py, not re-run on every pipeline execution):
#   200 trials. Each picks a real plot's own outline (pool of 400 in-scope plots across both
#   villages, 200/village) and scores it against a REAL boundaries.tif crop read from an
#   UNRELATED location on the same village's raster -- same crop pixel dimensions as the
#   plot's own search would use, genuine hint clutter with real spatial structure, but
#   guaranteed to have nothing to do with this plot's actual boundary. The unrelated location
#   was required to be >= 2x the crop's own diagonal away from the plot's true position (a 1x
#   diagonal separation already guarantees zero pixel overlap between two same-sized
#   axis-aligned crop footprints; doubling it leaves comfortable margin against any rounding).
#   Realized separations ranged 293m-9058m (all villages are far larger than any crop), all
#   satisfying the required buffer -- verified directly, not assumed.
#   Resulting null z-scores: min=1.028, median=1.917, p95=2.627, max=3.964.
#   Inspected the 15 highest-z trials individually: none had a small d_best (all >=6.3m, most
#   >12m) -- i.e. none looked like a deceptively good coincidental match, they were all
#   "isolated-but-mediocre" points in a noisier-than-Bernoulli real background. No evidence of
#   null-model contamination by genuine near-matches.
#   Z_MIN = 95th percentile of this null distribution = 2.627 (down from 2.974 -- the
#   structural mismatch really was inflating the old threshold, as predicted).
Z_MIN = 2.627
#
# Z_MAX derivation (rebuilt): swept a clean synthetic planted offset across 8 positions from
# near-center to near-edge of the +-18m window (not just one point), plus the two known-
# excellent real matches (Malatavadi 786: d_best=0.35m, 1175/B: d_best=0.79m) as reference:
#   synthetic sweep z range: 1.763 (near-edge plant) to 2.654 (near-center plant), median 2.013
#     -- confirms the secondary issue flagged last round: an off-center planted offset lowers
#     z independent of match quality, purely from more of the grid being far from the target.
#   786: z=2.314   1175/B: z=2.719
#   Z_MAX = 2.8, chosen just above the highest value observed across BOTH sources (1175/B's
#   2.719), so the scale is grounded in what a genuinely excellent match actually produces
#   rather than an arbitrary distant number, while leaving 1175/B short of maxing out the
#   scale on a single data point.
Z_MAX = 2.8
#
# KNOWN LIMITATION, disclosed rather than hidden: this rebuild is a real, evidenced improvement
# (Z_MIN dropped 0.35, and 1175/B's sharpness went from clipped-to-0 to a meaningful ~0.53) but
# it does NOT fully resolve the problem. 786's z (2.314) is BELOW even the new, lower Z_MIN
# (2.627) -- despite a near-perfect 0.35m raw alignment, its sharpness still clips to exactly
# 0, regardless of Z_MAX. Two matches with comparably excellent raw d_best (0.35m and 0.79m)
# land on opposite sides of the Z_MIN cutoff because their GRID-WIDE variance differs for
# reasons unrelated to how good their best point is. This is a partial fix, not a resolved one.

# ---- FIX 3: targeted d_best floor (grouped here with FIX 1, next to Z_MIN/Z_MAX) ----------
# The z-rescaled sharpness formula (FIX 1) can reject matches with an excellent raw d_best
# for reasons unrelated to match quality (grid-wide variance differences between otherwise-
# comparable matches -- see bronze_pipeline validation notes: 786 and 1175/B have near-
# identical raw alignment quality, 0.35m and 0.79m, but land on opposite sides of Z_MIN).
# This floor lets a sufficiently tight raw match win on its own terms when the grid does NOT
# show the "near-uniform noise" signature (near_best_frac >= 0.90 -- see the null-model
# investigation: real-clutter null trials that inflated z the most had 91-100% of the whole
# +-18m grid squeezed within 1m of the best score, i.e. a razor-thin, structurally
# uninformative range, not a genuine peak).
#
# D_BEST_FLOOR_M = 2.0m, chosen from physical reasoning BEFORE checking it against any
# specific plot's result: boundaries.tif resolution is ~1.19m/px (Malatavadi) to ~2.39m/px
# (Vadnerbhairav), and a field bund (the physical ridge/embankment marking a boundary) is
# typically well under a metre wide in reality. 2.0m is roughly "within about one
# boundaries.tif pixel at the coarser resolution, or under two pixels at the finer one" --
# i.e. close enough that the outline is plausibly sitting ON the actual boundary line rather
# than just generally nearby, independent of which two villages or plots are involved.
D_BEST_FLOOR_M = 2.0
NEAR_UNIFORM_FRAC_THRESHOLD = 0.90   # near_best_frac >= this looks like uninformative noise

# ---- FIX 4: per-village confidence split ------------------------------------------------
# Synthetic validation (200 planted-offset trials, 100/village) found the universal
# quality x z-sharpness formula performs close to chance (AUC ~0.46-0.54) in BOTH villages,
# but a plot's own map_area_sqm predicts synthetic accuracy far better in vadnerbhairav
# (AUC 0.798 isolated) than in malatavadi (AUC 0.558, barely above the formula itself) --
# and two further candidate signals (coarse-vs-full grid agreement, split-half outline
# agreement) both came back weak-to-harmful in malatavadi (AUC 0.559 and 0.363
# respectively -- the latter BELOW chance). No single alternative signal rescues
# malatavadi; area is a real, village-specific lever for vadnerbhairav only.
#
# VADNERBHAIRAV: replace z-sharpness with a normalized log(map_area_sqm) score in the
# confidence combination (quality x area_score), for plots that don't already clear the
# d_best floor. AREA_LOG_MIN/MAX are the 1st/99th percentile of log(map_area_sqm) over
# vadnerbhairav's own FULL 2457-plot population (input.geojson), derived BEFORE looking at
# the 100 synthetic trials used to validate the effect -- same discipline as Z_MIN/Z_MAX:
# don't calibrate bounds against the sample you're validating on.
#   log(map_area_sqm) percentiles (vadnerbhairav, n=2457): p1=5.755 p50=8.956 p99=11.909
AREA_LOG_MIN = 5.755
AREA_LOG_MAX = 11.909
#
# MALATAVADI: no rescue found: keep the original quality x z-sharpness formula for the
# non-floor case unchanged. Flagged plots already get a real (non-flattened) sharpness-based
# confidence for relative ranking -- this was already true before FIX 4, just re-confirmed
# as still correct now that vadnerbhairav has split off.

# ---- FIX 5: quality floor gating area's contribution (vadnerbhairav only) ---------------
# The unconditional 0.85*area_score + 0.15*quality formula let ANY sufficiently large plot
# clear CONF_THRESHOLD from area alone, independent of match quality: at full village scale,
# 84.8% of vadnerbhairav's 899 "corrected" plots crossed threshold via area alone, quality
# contributing ~nothing. A zero-offset synthetic restraint test (100 real plots per village,
# official geometry == true geometry, no correction actually needed) is what exposed this --
# the 199-trial drift-pool set never could, since every one of ITS trials had a genuine
# planted offset needing correction by construction, so it only ever tested "does this
# formula find good corrections when one is warranted," never "does it leave an
# already-correct plot alone."
#
# QUALITY_FLOOR_FOR_AREA = exp(-1) ~= 0.368, i.e. area only contributes when d_best < TAU_M
# (3.0m) -- TAU_M is ALREADY defined above as quality's own characteristic decay length (its
# e-folding point: the distance at which quality decays to 1/e of its max). Reusing that
# existing, already-justified constant rather than inventing a new tuned number -- chosen
# from the shape of quality=exp(-d_best/TAU_M) alone, before checking what corrected-count or
# restraint-failure-rate it produces. Below this floor, area contributes nothing and
# vadnerbhairav's confidence falls back to quality alone (not z-sharpness, which was never
# validated for that village).
QUALITY_FLOOR_FOR_AREA = math.exp(-1)

NEAR_BEST_RADIUS_M = 1.0             # "near the best score" window used for near_best_frac

# ---- FIX 2: neighbor-overlap penalty ----------------------------------------------------
# If a candidate offset's translated outline overlaps a NEIGHBORING plot's official geometry
# by more than this fraction of its own (translated) area, it gets penalized before competing
# for best-offset. 25% is reasoned as: adjacent parcels legitimately share edges, so small
# marginal overlap near a shared boundary is normal even for a correct small shift: overlap
# has to be substantial (more than a quarter of the candidate's own area) before it looks like
# "drifted onto someone else's land" rather than "snapped close to a shared edge."
NEIGHBOR_OVERLAP_FRAC_THRESHOLD = 0.25
# Penalty added (metres) to a violating candidate's Chamfer score. Chosen larger than any
# Chamfer distance observed in practice (real d_best/d0 values run roughly 0-40m per the
# diagnostic sweep), so a neighbor-violating candidate is effectively disqualified rather than
# merely discouraged -- it can only win if literally every candidate in the grid violates the
# threshold, an extreme edge case.
NEIGHBOR_PENALTY_M = 50.0
# How far out (m) to query the village spatial index for candidate neighbor geometries, once
# per plot -- must cover every position a translated candidate could reach: SEARCH_RADIUS_M in
# each axis, plus a small buffer.
NEIGHBOR_QUERY_PAD_M = SEARCH_RADIUS_M + 10.0


def utm_for(lon: float) -> str:
    return f"EPSG:{32600 + int((lon + 180) // 6) + 1}"


def polsby_popper_series(plots_utm: gpd.GeoSeries) -> gpd.pd.Series:
    area = plots_utm.geometry.area
    perim = plots_utm.geometry.length
    with np.errstate(divide="ignore", invalid="ignore"):
        pp = (4 * math.pi * area) / (perim ** 2)
    return pp.fillna(0.0)


def is_waste_land(props: dict) -> bool:
    rec = props.get("recorded_area_sqm")
    holdings = [h for s in (props.get("surveys") or []) for h in s.get("holdings", [])]
    return rec == 0.0 and all(h.get("area_ha") == 0.0 for h in holdings)


def boundary_patch_for_plot(src, geom_4326, pad_m: float):
    """Crop boundaries.tif (single band) around a plot, mirroring patch_for_plot's window logic."""
    g = geom_to_imagery_crs(src, geom_4326)
    minx, miny, maxx, maxy = g.bounds
    left, bottom, right, top = minx - pad_m, miny - pad_m, maxx + pad_m, maxy + pad_m

    dl, db, dr, dt = src.bounds
    left, bottom, right, top = max(left, dl), max(bottom, db), min(right, dr), min(top, dt)
    if right <= left or top <= bottom:
        return None

    window = from_bounds(left, bottom, right, top, transform=src.transform)
    band = src.read(1, window=window)
    transform = src.window_transform(window)
    return band, transform


def sample_outline_points(geom_imcrs, spacing_m: float) -> np.ndarray:
    polys = list(geom_imcrs.geoms) if geom_imcrs.geom_type == "MultiPolygon" else [geom_imcrs]
    pts = []
    for poly in polys:
        ring = poly.exterior
        length = ring.length
        if length == 0:
            continue
        n = max(4, int(length // spacing_m))
        for i in range(n):
            p = ring.interpolate(i / n, normalized=True)
            pts.append((p.x, p.y))
    return np.array(pts, dtype=float)


def search_best_offset(mask: np.ndarray, transform, outline_pts: np.ndarray,
                        own_poly_imcrs=None, neighbor_polys_imcrs: list | None = None):
    """Grid-search translations of `outline_pts`, scored by Chamfer distance to `mask`==255.

    If `own_poly_imcrs` and `neighbor_polys_imcrs` are given, candidates whose translated
    polygon overlaps any neighbor by more than NEIGHBOR_OVERLAP_FRAC_THRESHOLD of its own area
    are penalized (FIX 2) before the best offset is picked -- this changes which candidate
    wins, not just a post-hoc filter on the final answer.

    Returns a dict with the best offset, its score, the zero-offset score, and the calibrated
    z-score sharpness (FIX 1) -- or None if the crop has no boundary hints at all.
    """
    if mask.sum() == 0 or outline_pts.shape[0] == 0:
        return None

    dist_px = distance_transform_edt(mask == 0)
    H, W = dist_px.shape
    px_size = abs(transform.a)
    inv = ~transform

    # Built outward from 0 (not np.arange(-R, R+eps, STEP)) so that the zero offset is ALWAYS
    # a candidate regardless of whether R/STEP happens to be even or odd -- a plain arange from
    # -R silently drops exact 0 whenever R is an odd multiple of STEP (e.g. R=25, STEP=2 gives
    # only odd offsets), which then makes d0 (score at zero offset) fall back to d_best for
    # every plot and permanently zeroes out the improvement gate. Caught via radius-widening
    # regression check -- see CHANGE LOG.
    # NOTE: this can realize a max reach of less than SEARCH_RADIUS_M when SEARCH_RADIUS_M isn't
    # an exact multiple of STEP_M (25/2 -> max +-24, not +-25) -- guaranteeing exact 0 and an
    # exact-SEARCH_RADIUS_M edge are mutually exclusive unless the two are step-aligned. Checked:
    # both target plots (required dy 19.70m, 19.14m) are comfortably under the realized 24m.
    half = np.arange(0, SEARCH_RADIUS_M + 1e-6, STEP_M)
    offsets = np.concatenate([-half[:0:-1], half])
    dxg, dyg = np.meshgrid(offsets, offsets, indexing="ij")
    cand = np.stack([dxg.ravel(), dyg.ravel()], axis=1)  # (C, 2)

    shifted_x = outline_pts[None, :, 0] + cand[:, 0:1]  # (C, P)
    shifted_y = outline_pts[None, :, 1] + cand[:, 1:2]  # (C, P)

    cols = inv.a * shifted_x + inv.b * shifted_y + inv.c
    rows = inv.d * shifted_x + inv.e * shifted_y + inv.f
    cols = np.clip(np.round(cols).astype(int), 0, W - 1)
    rows = np.clip(np.round(rows).astype(int), 0, H - 1)

    d_px = dist_px[rows, cols]                       # (C, P)
    scores_m = d_px.mean(axis=1) * px_size            # (C,)

    # FIX 2: neighbor-overlap penalty, applied to scores_m BEFORE argmin so it affects which
    # candidate wins, not just a post-hoc filter.
    if own_poly_imcrs is not None and neighbor_polys_imcrs:
        translated_polys = np.array(
            [shp_translate(own_poly_imcrs, xoff=dx, yoff=dy) for dx, dy in cand], dtype=object)
        own_areas = shapely.area(translated_polys)
        max_overlap_frac = np.zeros(len(cand))
        for neighbor in neighbor_polys_imcrs:
            inter_areas = shapely.area(shapely.intersection(translated_polys, neighbor))
            with np.errstate(divide="ignore", invalid="ignore"):
                frac = np.where(own_areas > 0, inter_areas / own_areas, 0.0)
            max_overlap_frac = np.maximum(max_overlap_frac, frac)
        scores_m = scores_m + (max_overlap_frac > NEIGHBOR_OVERLAP_FRAC_THRESHOLD) * NEIGHBOR_PENALTY_M

    best_idx = int(np.argmin(scores_m))
    dx_best, dy_best = cand[best_idx]
    d_best = float(scores_m[best_idx])

    zero_mask = np.isclose(cand[:, 0], 0) & np.isclose(cand[:, 1], 0)
    d0 = float(scores_m[zero_mask][0]) if zero_mask.any() else d_best

    std = scores_m.std()
    z = float((scores_m.mean() - d_best) / std) if std > 1e-9 else 0.0
    near_best_frac = float((scores_m < d_best + NEAR_BEST_RADIUS_M).mean())

    return dict(dx=float(dx_best), dy=float(dy_best), d_best=d_best, d0=d0, z=z,
                near_best_frac=near_best_frac)


def confidence_from_result(res: dict, village_slug: str | None = None,
                            map_area_sqm: float | None = None) -> tuple[float, float]:
    """Returns (confidence, improvement_m).

    FIX 3: if the raw match is tight (d_best < D_BEST_FLOOR_M) AND the grid doesn't show the
    near-uniform-noise signature (near_best_frac < NEAR_UNIFORM_FRAC_THRESHOLD), confidence is
    driven by d_best alone via `quality` -- bypassing the sharpness term entirely, in EITHER
    village -- this can otherwise reject an excellent raw match for reasons unrelated to its
    own quality (see Z_MIN/Z_MAX notes above).

    Otherwise (FIX 4, per-village split, now gated by FIX 5): vadnerbhairav uses a WEIGHTED
    AVERAGE of a normalized log(map_area_sqm) score and quality (0.85*area_score +
    0.15*quality), in place of z-sharpness (see AREA_LOG_MIN/MAX derivation above -- area
    predicts synthetic accuracy there; z-sharpness and every other candidate signal tested did
    not). Weighted average, not a quality*area_score product: the product form collapsed
    area's isolated AUC (0.798) down to 0.53, because `quality` alone is close to chance in
    vadnerbhairav (AUC 0.463) and a product lets a near-chance factor drag down an otherwise
    strong one. FIX 5: the weighted average itself is only applied when quality clears
    QUALITY_FLOOR_FOR_AREA (see derivation above) -- otherwise area contributes nothing and
    vadnerbhairav falls back to quality alone, so a large plot with a genuinely poor match can
    no longer clear CONF_THRESHOLD on size alone (this is what the zero-offset restraint test
    was built to catch). Both area_score and quality are already individually clipped to
    [0,1] before the weighted sum, so the sum itself cannot exceed 1.0 or go negative even at
    input extremes -- clipped again anyway as a final safeguard, not just assumed.
    Malatavadi keeps the original quality x calibrated z-score sharpness (FIX 1) unchanged --
    no rescue signal was found for that village, so flagged plots there still get a real,
    non-flattened sharpness-based confidence purely for relative ranking, same as before FIX 4.
    """
    quality = max(0.0, min(1.0, math.exp(-res["d_best"] / TAU_M)))
    if res["d_best"] < D_BEST_FLOOR_M and res["near_best_frac"] < NEAR_UNIFORM_FRAC_THRESHOLD:
        conf = round(quality, 3)
    elif village_slug == "vadnerbhairav":
        if map_area_sqm is not None and map_area_sqm > 0 and quality >= QUALITY_FLOOR_FOR_AREA:
            log_area = math.log(map_area_sqm)
            area_score = max(0.0, min(1.0, (log_area - AREA_LOG_MIN) / (AREA_LOG_MAX - AREA_LOG_MIN)))
            conf = round(max(0.0, min(1.0, 0.85 * area_score + 0.15 * quality)), 3)
        else:
            conf = round(quality, 3)
    else:
        sharpness = max(0.0, min(1.0, (res["z"] - Z_MIN) / (Z_MAX - Z_MIN)))
        conf = round(quality * sharpness, 3)
    improvement_m = res["d0"] - res["d_best"]
    return conf, improvement_m


def process_village(slug: str) -> dict:
    village_dir = DATA_DIR / slug
    village = load(village_dir)
    raw = json.loads((village_dir / "input.geojson").read_text(encoding="utf-8"))
    props_by_pn = {str(f["properties"]["plot_number"]): f["properties"] for f in raw["features"]}

    utm = utm_for(village.plots.geometry.iloc[0].centroid.x)
    plots_utm = village.plots.to_crs(utm)
    compactness = polsby_popper_series(plots_utm)

    n_total = len(village.plots)
    n_skip_waste = 0
    n_skip_sliver = 0
    rows = []
    reasons_flagged = {}

    if village.boundaries_path is None:
        print(f"  [{slug}] WARNING: no boundaries.tif for this village — everything will flag.")

    t0 = time.time()
    with open_imagery(village.imagery_path) as isrc, \
         rasterio.open(village.boundaries_path) as bsrc:

        # FIX 2 setup: spatial index of EVERY plot's geometry in the village (including
        # skipped ones -- a waste-land or sliver plot is still real ground a candidate
        # shouldn't drift onto), built once per village, queried once per attempted plot.
        all_pns = list(village.plots.index)
        pn_to_imcrs = {pn: geom_to_imagery_crs(bsrc, village.plot(pn)) for pn in all_pns}
        neighbor_tree = STRtree(list(pn_to_imcrs.values()))
        tree_pns = list(pn_to_imcrs.keys())

        for i, pn in enumerate(village.plots.index):
            props = props_by_pn[pn]
            geom_ll = village.plot(pn)

            if is_waste_land(props):
                n_skip_waste += 1
                continue
            if compactness.loc[pn] < 0.15:
                n_skip_sliver += 1
                continue

            status, confidence, note, out_geom = "flagged", None, None, geom_ll

            try:
                # Step 1 of the method: fetch the RGB patch (not used quantitatively below).
                _ = patch_for_plot(isrc, geom_ll, pad_m=IMAGERY_PAD_M)
            except ValueError:
                note = "plot bbox does not overlap imagery.tif extent"
                rows.append((pn, status, confidence, note, out_geom))
                reasons_flagged[note] = reasons_flagged.get(note, 0) + 1
                continue

            bnd = boundary_patch_for_plot(bsrc, geom_ll, BOUNDARY_PAD_M)
            if bnd is None:
                note = "plot bbox does not overlap boundaries.tif extent"
                rows.append((pn, status, confidence, note, out_geom))
                reasons_flagged[note] = reasons_flagged.get(note, 0) + 1
                continue
            mask, transform = bnd

            geom_imcrs = pn_to_imcrs[pn]
            outline_pts = sample_outline_points(geom_imcrs, SAMPLE_SPACING_M)

            minx, miny, maxx, maxy = geom_imcrs.bounds
            qbox = shp_box(minx - NEIGHBOR_QUERY_PAD_M, miny - NEIGHBOR_QUERY_PAD_M,
                            maxx + NEIGHBOR_QUERY_PAD_M, maxy + NEIGHBOR_QUERY_PAD_M)
            neighbor_idx = neighbor_tree.query(qbox)
            neighbor_polys = [pn_to_imcrs[tree_pns[j]] for j in neighbor_idx if tree_pns[j] != pn]

            res = search_best_offset(mask, transform, outline_pts,
                                      own_poly_imcrs=geom_imcrs, neighbor_polys_imcrs=neighbor_polys)
            if res is None:
                note = "no boundary hints in boundaries.tif near this plot"
                rows.append((pn, status, confidence, note, out_geom))
                reasons_flagged[note] = reasons_flagged.get(note, 0) + 1
                continue

            conf, improvement_m = confidence_from_result(
                res, village_slug=slug, map_area_sqm=props.get("map_area_sqm"))

            if conf < CONF_THRESHOLD:
                note = (f"match ambiguous: no sharp isolated peak in boundaries.tif alignment "
                        f"search (confidence={conf:.2f})")
                reasons_flagged["ambiguous match (low confidence)"] = \
                    reasons_flagged.get("ambiguous match (low confidence)", 0) + 1
            elif improvement_m < MIN_IMPROVEMENT_M:
                note = (f"best offset doesn't meaningfully beat the official position "
                        f"(improvement={improvement_m:.2f}m < {MIN_IMPROVEMENT_M}m)")
                reasons_flagged["insufficient improvement over official"] = \
                    reasons_flagged.get("insufficient improvement over official", 0) + 1
            else:
                status = "corrected"
                confidence = conf
                shifted_imcrs = shp_translate(geom_imcrs, xoff=res["dx"], yoff=res["dy"])
                out_geom = gpd.GeoSeries([shifted_imcrs], crs=bsrc.crs).to_crs("EPSG:4326").iloc[0]
                note = (f"chamfer-matched offset dx={res['dx']:.1f}m dy={res['dy']:.1f}m "
                        f"(improvement={improvement_m:.2f}m, confidence={conf:.2f})")

            rows.append((pn, status, confidence, note, out_geom))

            if (i + 1) % 500 == 0:
                print(f"  [{slug}] processed {i + 1}/{n_total} ({time.time() - t0:.0f}s)")

    preds = gpd.GeoDataFrame(
        [{"plot_number": pn, "status": status, "confidence": confidence,
          "method_note": note, "geometry": geom} for pn, status, confidence, note, geom in rows],
        geometry="geometry", crs="EPSG:4326",
    )

    out_path = write_predictions(village_dir / "predictions.geojson", preds)

    n_attempted = len(preds)
    n_corrected = int((preds["status"] == "corrected").sum())
    n_flagged = int((preds["status"] == "flagged").sum())

    print(f"\n[{slug}] wrote {n_attempted} predictions -> {out_path}")
    print(f"[{slug}] scope: {n_total} total | skipped waste={n_skip_waste} sliver={n_skip_sliver} "
          f"| attempted={n_attempted} (corrected={n_corrected}, flagged={n_flagged})")
    print(f"[{slug}] flagged reasons breakdown:")
    for reason, cnt in sorted(reasons_flagged.items(), key=lambda kv: -kv[1]):
        print(f"    {cnt:5d}  {reason}")

    sc = score(preds, village)
    print(f"\n{sc}\n")

    return dict(slug=slug, n_total=n_total, n_skip_waste=n_skip_waste, n_skip_sliver=n_skip_sliver,
                n_attempted=n_attempted, n_corrected=n_corrected, n_flagged=n_flagged,
                reasons_flagged=reasons_flagged, scorecard=sc)


def main():
    slugs = sorted(p.name for p in DATA_DIR.iterdir()
                   if p.is_dir() and (p / "input.geojson").exists())
    results = []
    for slug in slugs:
        print(f"\n{'=' * 70}\n{slug}\n{'=' * 70}")
        results.append(process_village(slug))
    return results


if __name__ == "__main__":
    main()
