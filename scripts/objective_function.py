"""Temperature-stability objective function (KPI) of the CHE 126 data-science project, computed
from this repository's current property tables plus its pinned experimental rows.

    uv run --frozen python scripts/objective_function.py --import-from CHECKOUT

A port of objective_function/objective_function.ipynb (cells 3-9) of
github.com/archiitectures/che126_data_science: every property series is scored at each
temperature by its departure from its own reference-temperature mean (25 C, else its lowest
T), d = |x(T) - x_ref| / SD, with the bounded penalties tanh(d)^2 ("sigmoid") and
d^2 / (1 + d^2) ("normalized squared error"). Property means are summed per polymer and
temperature with fixed weights: 0.8/3 each for thermal shrinkage, tensile strength and
puncture force, 0.04 each for density, porosity, compressibility, surface tension and thermal
expansion (full coverage 0-1, lower is more stable). The SD is the reference replicates' SD,
else the SD of same-polymer series means at the same reference T, else the pooled
within-temperature replicate SD; series without one are excluded.

Simulation rows come from results/analysis/property_values_wide.csv and
results/analysis/puncture/results.json (the upstream collector's column rules); the
experimental rows (collected separator porosity, custom area-shrinkage pairs) from
data/objective_function/experimental_rows.csv, rebuilt from a checkout with --import-from.
For display (``display``), as upstream: scores held across the union of measured
temperatures (the previous measured value, the first before the range), Gaussian smoothing
(sigma 10 C) over measured temperatures, +-1 observed SD bands.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
EXPT_CSV = ROOT / "data/objective_function/experimental_rows.csv"
UPSTREAM = "https://github.com/archiitectures/che126_data_science"
FIELDS = [
    "origin", "system", "polymer", "morphology", "resolution", "stage", "segment", "property",
    "variant", "value", "unit", "temperature_C", "temperature_role", "strain_rate_per_s",
    "direction", "observation_id", "source_url", "source_row", "quality_flags",
]  # fmt: skip
PROPERTIES = (
    "puncture_force", "tensile_strength", "thermal_expansion", "compressibility", "density",
    "surface_tension", "thermal_shrinkage", "porosity",
)  # fmt: skip
HIGH_PRIORITY = {"thermal_shrinkage", "tensile_strength", "puncture_force"}
BASELINE_PROPERTIES = {"surface_tension", "compressibility", "thermal_expansion", "puncture_force"}
WEIGHTS = {p: 0.8 / 3 if p in HIGH_PRIORITY else 0.2 / 5 for p in PROPERTIES}
SMOOTHING_SIGMA_C = 10.0
METRICS = ("sigmoid", "mse")  # tanh(d)^2, d^2/(1+d^2)


def _definition(label: str):
    """(property, variant, unit, factor) of a property_values_wide.csv column, or None."""
    rules = [
        ("Peak stress and peak strain: peak stress", "tensile_strength", "peak_true_stress",
         "MPa", 1),
        ("Isothermal compressibility", "compressibility", "isothermal", "GPa^-1", 1),
        ("Density ρ(T): density", "density", "bulk", "kg/m3", 1000),
        ("Interior (plateau) density", "density", "film_interior", "kg/m3", 1000),
        ("Surface tension γ(T): gamma", "surface_tension", "film_interface", "mN/m", 1),
        ("Volumetric thermal expansion", "thermal_expansion", "bulk_volumetric", "K^-1", 1),
        ("Linear thermal expansion", "thermal_expansion", "bulk_linear", "K^-1", 1),
    ]  # fmt: skip
    for prefix, prop, variant, unit, factor in rules:
        if label.startswith(prefix):
            return prop, variant, unit, factor
    if "Film thermal expansion" in label:
        variant = "film_volumetric" if "alpha_V(film)" in label else "film_normal"
        return "thermal_expansion", variant, "K^-1", 1
    return None


def _s(v) -> str:
    """A value as the upstream CSV round trip leaves it."""
    return "" if v is None else str(v)


def sim_rows(wide_csv: Path, puncture_json: Path | None = None) -> list[dict]:
    """Simulation rows: every finite property value of the wide table (one per column) and
    each puncture run's peak force (N)."""
    rows = []
    with wide_csv.open(newline="") as fh:
        for src in csv.DictReader(fh):
            for label, raw in src.items():
                rule = _definition(label)
                if not rule or not raw:
                    continue
                try:
                    x = float(raw)
                except ValueError:
                    continue
                if not math.isfinite(x):
                    continue
                prop, variant, unit, factor = rule
                rows.append({
                    "origin": "simulation", "system": src["system"],
                    "polymer": src["polymer"].upper(), "morphology": src["kind"],
                    "resolution": src["resolution"], "stage": src["stage"],
                    "segment": src["segment"], "property": prop, "variant": variant,
                    "value": _s(x * factor), "unit": unit, "temperature_C": src["T_C"],
                    "temperature_role": "measurement" if src["T_C"] else "interval",
                    "strain_rate_per_s": src["strain_rate_per_s"],
                    "direction": src["axis_or_layer"],
                })  # fmt: skip
    if puncture_json and puncture_json.exists():
        for run in json.loads(puncture_json.read_text()).get("runs", []):
            f = (run.get("summary") or {}).get("f_peak_nN")
            if f is None or not math.isfinite(f):
                continue
            rows.append({
                "origin": "simulation", "system": run["system"], "polymer": "PE",
                "morphology": "amorph", "resolution": _s(run["resolution"]),
                "stage": run["stage"], "segment": _s(run.get("tag", "")),
                "property": "puncture_force", "variant": "peak_indenter_force",
                "value": _s(f * 1e-9), "unit": "N", "temperature_C": _s(run["t_c"]),
                "temperature_role": "measurement", "strain_rate_per_s": "", "direction": "z",
            })  # fmt: skip
    return [{k: r.get(k, "") for k in FIELDS} for r in rows]


def read_rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        return [{k: r.get(k, "") or "" for k in FIELDS} for r in csv.DictReader(fh)]


def import_experimental(checkout: Path) -> list[dict]:
    """The experimental rows the upstream notebook scores, from a checkout: collected
    separator porosity (objective_function/data/properties.csv, origin 'collected') and the
    quantified custom area-shrinkage pairs (data/paired_shrinkage*.csv)."""
    rev = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "--short", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()  # fmt: skip
    rows = []
    for r in read_rows(checkout / "objective_function/data/properties.csv"):
        if r["origin"] == "collected" and r["property"] == "porosity":
            rows.append(r)
    for name in ("paired_shrinkage.csv", "paired_shrinkage (1).csv"):
        with (checkout / "data" / name).open(encoding="utf-8-sig", newline="") as fh:
            for line, pair in enumerate(csv.DictReader(fh), 2):
                if pair["pair_status"] != "quantified":
                    continue
                eid = pair["experiment_id"]
                rows.append({k: "" for k in FIELDS} | {
                    "origin": "custom_experiment", "polymer": eid.split("_")[1],
                    "system": eid, "observation_id": eid, "property": "thermal_shrinkage",
                    "variant": "area", "unit": "%", "temperature_C": pair["temperature_C"],
                    "value": pair["shrinkage_percent"],
                    "source_url": f"{UPSTREAM}/blob/{rev}/data/{name}", "source_row": str(line),
                    "quality_flags": "Exploratory comparison; exposure duration not provided",
                })  # fmt: skip
    return rows


def _align(row: dict):
    """Value in the comparison unit (upstream ``align``) of the non-baseline properties."""
    p, unit, x = row["property"], row["unit"], float(row["value"])
    if not math.isfinite(x):
        return None
    if p == "density" and unit == "kg/m3":
        return x / 1000
    units = {"density": "g/cm³", "porosity": "%", "tensile_strength": "MPa",
             "thermal_shrinkage": "%"}  # fmt: skip
    return x if unit == units.get(p) else None


def _baseline_key(row: dict) -> tuple:
    common = tuple(row[k] for k in ("origin", "polymer", "property", "unit", "variant"))
    prop = row["property"]
    if prop in {"porosity", "thermal_shrinkage"}:
        return common + (row["temperature_role"],)
    system, stage = row["system"], row["stage"]
    if prop == "puncture_force":
        system = re.sub(r"_\d+(?:\.\d+)?C(?=_)", "", system, count=1)
    if prop in {"puncture_force", "tensile_strength"}:
        stage = re.sub(r"^(puncture|tensile)_\d+(?:\.\d+)?C(?=_|$)", r"\1", stage)
    return common + (system, stage, row["morphology"], row["resolution"], row["direction"],
                     row["strain_rate_per_s"])  # fmt: skip


def _measurement_key(row: dict) -> tuple:
    return tuple(row[k] for k in ("origin", "system", "polymer", "morphology", "resolution",
                                  "stage", "segment", "property", "variant",
                                  "strain_rate_per_s", "temperature_C"))  # fmt: skip


def _sd(values) -> float | None:
    if len(values) < 2:
        return None
    sd = float(np.std(values, ddof=1))
    return sd if math.isfinite(sd) and sd > 0 else None


def penalties(d: float) -> tuple[float, float]:
    """(tanh(d)^2, d^2 / (1 + d^2)): 0 at d = 0, rising monotonically to 1."""
    mse = 1 / (1 + (1 / d) ** 2) if d > 1 else d * d / (1 + d * d)
    return float(np.tanh(d) ** 2), float(mse)


def _exclusion(row: dict, components: set) -> str | None:
    prop = row["property"]
    if prop not in WEIGHTS:
        return "No configured KPI"
    if (
        prop == "tensile_strength"
        and row["origin"] == "simulation"
        and row["morphology"] != "crystal"
    ):
        return "Tensile KPI uses crystalline simulations only"
    if prop == "porosity" and row["temperature_role"] == "exposure":
        return "Post-heating porosity is a separate test condition"
    if prop == "density" and row["polymer"] != "PE":
        return "PE density scope"
    if prop == "thermal_shrinkage" and row["origin"] != "custom_experiment":
        return "Exposure duration unavailable"
    if prop == "thermal_expansion" and row["variant"] != "bulk_specific_volume":
        return "KPI uses pointwise bulk volume change"
    if not row["temperature_C"]:
        return "Missing point temperature"
    if "mean" in row["direction"].lower() and _measurement_key(row) in components:
        return "Redundant axis summary"
    return None


def score(rows: list[dict]) -> dict:
    """Penalty per observation and the measured KPI per (polymer, T) (upstream cell 7).

    Returns {"penalties": [...], "excluded": [...], "kpis": [...], "groups": {(polymer, T,
    property): [penalty rows]}}."""
    # thermal expansion as the bulk specific volume 1/rho (V(T)/V(ref) at fixed mass)
    expansion = [
        r | {"property": "thermal_expansion", "variant": "bulk_specific_volume",
             "unit": "m³/kg", "value": _s(1 / float(r["value"]))}
        for r in rows
        if (r["origin"], r["property"], r["variant"], r["unit"])
        == ("simulation", "density", "bulk", "kg/m3")
        and r["temperature_C"] and math.isfinite(float(r["value"])) and float(r["value"]) > 0
    ]  # fmt: skip
    scoring = rows + expansion
    components = {_measurement_key(r) for r in rows if r["direction"] in {"x", "y", "z"}}
    excluded, eligible = [], []
    series = defaultdict(lambda: defaultdict(list))
    for i, row in enumerate(scoring):
        reason = _exclusion(row, components)
        if reason is None:
            t = float(row["temperature_C"])
            x = float(row["value"]) if row["property"] in BASELINE_PROPERTIES else _align(row)
            if x is None or not math.isfinite(x) or not math.isfinite(t):
                reason = "Invalid value, unit or temperature"
        if reason:
            excluded.append(row | {"exclusion_reason": reason})
            continue
        key = _baseline_key(row)
        eligible.append((row, key, t, x))
        series[key][t].append(x)
    ref_t = {k: 25.0 if 25.0 in g else min(g) for k, g in series.items()}
    ref_values = {k: g[ref_t[k]] for k, g in series.items()}
    centers = {k: float(np.mean(v)) for k, v in ref_values.items()}
    peers = defaultdict(list)
    for k, c in centers.items():
        peers[(k[:5], ref_t[k])].append(c)
    scales = {}
    for k, reps in ref_values.items():
        sd = _sd(reps)
        if sd is not None:
            scales[k] = (sd, "reference replicates")
            continue
        sd = _sd(peers[(k[:5], ref_t[k])])
        if sd is not None:
            scales[k] = (sd, "matched-temperature series means")
            continue
        groups = series[k].values()
        dof = sum(len(v) - 1 for v in groups)
        if dof:
            sd = math.sqrt(sum(sum((x - np.mean(v)) ** 2 for x in v) for v in groups) / dof)
            if sd > 0 and math.isfinite(sd):
                scales[k] = (sd, "pooled within-temperature replicates")
    out, groups, seen = [], defaultdict(list), set()
    for row, key, t, x in eligible:
        if row["property"] == "thermal_expansion" and len(series[key]) < 2:
            reason = "Single-temperature series cannot measure expansion stability"
        elif key not in scales:
            reason = "No positive comparable sample SD"
        elif t == ref_t[key] and key in seen:
            reason = "Included in reference mean"
        else:
            reason = None
        if reason:
            excluded.append(row | {"exclusion_reason": reason})
            continue
        if t == ref_t[key]:  # the reference temperature scores once, at its mean (d = 0)
            seen.add(key)
            x = centers[key]
        sd, source = scales[key]
        d = abs(x - centers[key]) / sd
        sig, mse = penalties(d)
        rec = row | {"aligned_value": x, "baseline_temperature_C": ref_t[key],
                     "baseline": centers[key], "scoring_sd": sd, "scoring_sd_source": source,
                     "d": d, "sigmoid": sig, "mse": mse}  # fmt: skip
        out.append(rec)
        groups[(row["polymer"], t, row["property"])].append(rec)
    material = defaultdict(dict)
    for (polymer, t, prop), obs in groups.items():
        material[(polymer, t)][prop] = obs
    kpis = []
    for (polymer, t), props in sorted(material.items()):
        kpis.append({
            "polymer": polymer, "temperature_C": t,
            **{f"{m}_kpi": sum(WEIGHTS[p] * float(np.mean([r[m] for r in o]))
                               for p, o in props.items()) for m in METRICS},
            "properties": ";".join(sorted(props)), "property_count": len(props),
            "weight_coverage": sum(WEIGHTS[p] for p in props),
            "observation_count": sum(len(o) for o in props.values()),
        })  # fmt: skip
    return {"penalties": out, "excluded": excluded, "kpis": kpis, "groups": dict(groups)}


def display(groups: dict) -> dict:
    """The upstream display (cell 9) of the measured property scores ``groups``.

    contributions / spread: mean and sample SD (n >= 2) of each metric per (polymer, T,
    property); grid: the union of measured T; held: {(polymer, T, prop): 'held_previous' or
    'held_endpoint'} for grid T a series did not measure (scored with its previous measured
    value, or the first before its range); smooth: the Gaussian-smoothed (sigma 10 C)
    measured scores carried onto the grid the same way; totals: per polymer and grid T, the
    weighted sums of the held ('grid') and smoothed ('display') scores."""
    contrib = {k: tuple(float(np.mean([r[m] for r in o])) for m in METRICS)
               for k, o in groups.items()}  # fmt: skip
    spread = {k: tuple(float(np.std([r[m] for r in o], ddof=1)) for m in METRICS)
              for k, o in groups.items() if len(o) >= 2}  # fmt: skip
    grid = sorted({t for _, t, _ in contrib})
    held, scores, smooth = {}, dict(contrib), {}
    for polymer, prop in sorted({(p, q) for p, _, q in contrib}):
        measured = sorted((t, s) for (p, t, q), s in contrib.items() if (p, q) == (polymer, prop))
        temps = np.array([t for t, _ in measured])
        vals = np.array([s for _, s in measured])
        w = np.exp(-0.5 * ((temps[:, None] - temps[None, :]) / SMOOTHING_SIGMA_C) ** 2)
        sm = (w @ vals) / w.sum(axis=1, keepdims=True)
        for t in grid:
            k = max(0, int(np.searchsorted(temps, t, side="right")) - 1)
            smooth[(polymer, t, prop)] = tuple(float(v) for v in sm[k])
            if (polymer, t, prop) not in contrib:
                scores[(polymer, t, prop)] = tuple(vals[k])
                held[(polymer, t, prop)] = "held_previous" if t >= temps[0] else "held_endpoint"
    totals = []
    for polymer in sorted({k[0] for k in scores}):
        for t in grid:
            keys = sorted(k for k in scores if k[:2] == (polymer, t))
            sd = [
                float(np.hypot.reduce([WEIGHTS[k[2]] * spread[k][j] for k in keys]))
                if all(k in spread for k in keys) else math.nan
                for j in range(len(METRICS))
            ]  # fmt: skip
            totals.append({
                "polymer": polymer, "temperature_C": t,
                **{f"{m}_grid": sum(WEIGHTS[k[2]] * scores[k][j] for k in keys)
                   for j, m in enumerate(METRICS)},
                **{f"{m}_display": sum(WEIGHTS[k[2]] * smooth[k][j] for k in keys)
                   for j, m in enumerate(METRICS)},
                **{f"{m}_sd": sd[j] for j, m in enumerate(METRICS)},
                "properties": ";".join(k[2] for k in keys), "property_count": len(keys),
                "weight_coverage": sum(WEIGHTS[k[2]] for k in keys),
                "estimated_property_count": sum(k in held for k in keys),
            })  # fmt: skip
    return {"contributions": contrib, "spread": spread, "grid": grid, "held": held,
            "smooth": smooth, "totals": totals}  # fmt: skip


def compute(analysis: Path, expt_csv: Path = EXPT_CSV) -> dict:
    """score() and display() of the simulation rows from ``analysis`` plus the experimental
    rows; {} if the wide property table is missing."""
    wide = analysis / "property_values_wide.csv"
    if not wide.exists():
        return {}
    rows = sim_rows(wide, analysis / "puncture" / "results.json")
    n_sim = len(rows)
    if expt_csv.exists():
        rows += read_rows(expt_csv)
    res = score(rows)
    res["display"] = display(res["groups"])
    res["n_sim"], res["n_expt"] = n_sim, len(rows) - n_sim
    return res


# Battery indicators set against the KPI (upstream plot_efficiency_tradeoff.py), (T in C, value).
# Landini & O'Donovan, J. Energy Storage 48, 103680 (2022), Table 5: discharge efficiency (%)
# of fresh Li-ion pouch cells, 1C charge / 2C discharge, isothermal cell surface.
DISCHARGE_EFFICIENCY = (
    (0, 70.9), (5, 76.7), (10, 77.2), (15, 80.7), (20, 83.4), (25, 85.9), (27.5, 87.1),
    (30, 88.2), (35, 90.0), (40, 92.2), (45, 93.8), (50, 94.7),
)  # fmt: skip
# Wang et al., Adv. Sci. 8, 2101646 (2021), Table 1: bulk ionic conductivity (mS/cm) of
# 4.0 M LiFSA/DMC (the -20 and -10 C values lie below the KPI range).
CONDUCTIVITY = ((25, 3.1), (55, 7.3), (70, 9.9), (90, 14), (100, 16), (120, 19))


def _equal_span(values: np.ndarray) -> np.ndarray:
    """Minimum -> 100, maximum -> 200."""
    span = np.ptp(values)
    if span <= 0:
        raise ValueError("a constant indicator cannot be range-normalized")
    return 100 * (1 + (values - values.min()) / span)


def tradeoff(indicator, kpi) -> dict:
    """An indicator against the KPI over their shared T range (upstream ``plot_tradeoff``).

    ``indicator`` and ``kpi`` are (T, value) pairs. Both are linearly interpolated onto the
    shared range's whole degrees plus every measured T inside it and scaled to 100-200 over
    the range (a flat KPI is held at 100); ratio = indicator index / KPI index. Returns
    {"T", "indicator", "kpi", "ratio" (arrays), "measured_indicator", "measured_kpi" (bool
    masks of the T where each was given), "range", "flat_kpi"}."""
    xi, yi = (np.array(v, float) for v in zip(*sorted(indicator), strict=True))
    xk, yk = (np.array(v, float) for v in zip(*sorted(kpi), strict=True))
    lo, hi = max(xi[0], xk[0]), min(xi[-1], xk[-1])
    within = xk[(xk >= lo) & (xk <= hi)]
    if len(within) < 2:
        raise ValueError("fewer than two KPI temperatures in the shared range")
    t = np.unique(np.r_[lo, hi, np.arange(np.ceil(lo), np.floor(hi) + 1),
                        xi[(xi >= lo) & (xi <= hi)], within])  # fmt: skip
    ind = _equal_span(np.interp(t, xi, yi))
    k = np.interp(t, xk, yk)
    flat = bool(np.ptp(k) <= 1e-12)
    kidx = np.full_like(k, 100.0) if flat else _equal_span(k)
    return {"T": t, "indicator": ind, "kpi": kidx, "ratio": ind / kidx,
            "measured_indicator": np.isin(t, xi), "measured_kpi": np.isin(t, xk),
            "range": (float(lo), float(hi)), "flat_kpi": flat}  # fmt: skip


def write_csv(path: Path, records: list[dict]) -> None:
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=list(records[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(records)
    path.write_text(buf.getvalue(), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--import-from", type=Path, required=True,
                    help="a che126_data_science checkout: rewrite " + str(EXPT_CSV.relative_to(ROOT)))  # fmt: skip
    a = ap.parse_args(argv)
    rows = import_experimental(a.import_from)
    EXPT_CSV.parent.mkdir(parents=True, exist_ok=True)
    write_csv(EXPT_CSV, rows)
    print(f"wrote {EXPT_CSV} ({len(rows)} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
