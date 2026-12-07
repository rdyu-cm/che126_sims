"""UA PE vs UA iPP per temperature, for the interactive comparison page.

Writes results/presentation/pe_vs_ipp.csv, one row per property and temperature with both
polymers side by side:

- density, kappa_T (bulk sweep, 25-160 C) and gamma (5 nm slit pore sweep): the per-T
  values of fig9_local_slopes.csv (presentation_figures.py), SEM from the block means
  (sem_raw, no Birge scaling);
- alpha_V: that table's 3-point central differences of the measured densities;
- Rg: only the 500 K melt holds (extend, ~100 ns), the one temperature where both chains pass
  the end-to-end ACF < 1/e and COM MSD >= 2 <Rg^2> tests (the 5-25 ns sweep steps are shorter
  than the chain relaxation). Each row says whether both pass; a failing one is not written.

Usage: uv run --frozen python scripts/pe_ipp_data.py [--out PATH]
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIG9 = ROOT / "results/presentation/fig9_local_slopes.csv"
SYSTEMS = {
    "amorph": {"pe": "pe_ua_amorph_n40_c240_s1", "ipp": "ipp_ua_amorph_n40_c240_s1"},
    "pore": {"pe": "pe_ua_pore_w5nm_n40_c240_s1", "ipp": "ipp_ua_pore_w5nm_n40_c240_s1"},
}
PROPERTIES = [  # property, system kind, fig9 row kind, unit
    ("density", "amorph", "value", "g/cm³"),
    ("alpha_V", "amorph", "slope_central3", "1e-4 /K"),
    ("kappa_T", "amorph", "value", "1/GPa"),
    ("gamma", "pore", "value", "mN/m"),
]
ACF_MAX, MSD_RG2_MIN = math.exp(-1.0), 2.0  # the equilibration tests, at half the hold
FIELDS = ["property", "T_C", "pe", "pe_sem", "ipp", "ipp_sem", "unit", "source"]


def fig9_rows():
    with FIG9.open() as fh:
        return list(csv.DictReader(fh))


def per_temperature(rows):
    out = []
    for prop, kind, row_kind, unit in PROPERTIES:
        by = {}
        for pol, system in SYSTEMS[kind].items():
            for r in rows:
                if r["system"] == system and r["property"] == prop and r["kind"] == row_kind:
                    by.setdefault(float(r["t_c"]), {})[pol] = r
        for t in sorted(by):
            pe, ipp = by[t].get("pe"), by[t].get("ipp")
            if not (pe and ipp):
                continue
            seg = "hold" if "hold" in pe["segment_kinds"] else "sweep step"
            out.append(
                {
                    "property": prop,
                    "T_C": f"{t:g}",
                    "pe": float(pe["value"]),
                    "pe_sem": float(pe["sem_raw"]),
                    "ipp": float(ipp["value"]),
                    "ipp_sem": float(ipp["sem_raw"]),
                    "unit": unit,
                    "source": f"{kind} sweep, {seg}"
                    + (" (3-point central difference)" if row_kind == "slope_central3" else ""),
                }
            )
    return out


def rg_500k():
    vals = {}
    for pol, system in SYSTEMS["amorph"].items():
        res = json.loads((ROOT / "results/analysis" / system / "extend/results.json").read_text())
        tr = res["traj"]
        ok = (
            tr["relaxation"]["ree"]["acf_at_max"] < ACF_MAX
            and tr["com_msd"]["msd_rg2_end"] >= MSD_RG2_MIN
        )
        if not ok:
            return []
        vals[pol] = (tr["rg"]["rg_A"]["mean"], tr["rg"]["rg_A"]["sem"], res["stats"]["t_c"]["mean"])
    t = vals["pe"][2]
    return [
        {
            "property": "rg",
            "T_C": f"{t:.0f}",
            "pe": vals["pe"][0],
            "pe_sem": vals["pe"][1],
            "ipp": vals["ipp"][0],
            "ipp_sem": vals["ipp"][1],
            "unit": "Å",
            "source": "500 K melt hold (equilibrated: ACF < 1/e, COM MSD >= 2 Rg²)",
        }
    ]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=ROOT / "results/presentation/pe_vs_ipp.csv")
    args = ap.parse_args(argv)
    rows = per_temperature(fig9_rows()) + rg_500k()
    with args.out.open("w", newline="") as fh:
        w = csv.DictWriter(fh, FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow({k: f"{v:.6g}" if isinstance(v, float) else v for k, v in r.items()})
    print(args.out, len(rows), "rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
