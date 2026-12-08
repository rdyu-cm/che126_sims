import importlib.util
import math
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
_spec = importlib.util.spec_from_file_location(
    "objective_function", REPO / "scripts/objective_function.py"
)
of = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(of)


def _row(**kw):
    base = {k: "" for k in of.FIELDS}
    base |= {"origin": "simulation", "polymer": "PE", "system": "s", "stage": "sweep",
             "resolution": "cg", "morphology": "amorph", "temperature_role": "measurement"}  # fmt: skip
    return base | {k: str(v) for k, v in kw.items()}


def test_penalties_bounded_and_monotonic():
    ds = [0.0, 0.01, 0.1, 1.0, 10.0, 1e4]
    vals = [of.penalties(d) for d in ds]
    assert vals[0] == (0.0, 0.0)
    assert all(0 <= v <= 1 for pair in vals for v in pair)
    assert all(vals[i][j] <= vals[i + 1][j] for i in range(len(vals) - 1) for j in (0, 1))
    assert of.penalties(1.0)[1] == pytest.approx(0.5)


def test_weights_sum_to_one():
    assert sum(of.WEIGHTS.values()) == pytest.approx(1.0)
    assert of.WEIGHTS["puncture_force"] == pytest.approx(0.8 / 3)
    assert of.WEIGHTS["density"] == pytest.approx(0.04)


def test_score_reference_replicates_and_hold():
    # surface tension: two 25 C replicates (SD = 1), one point at 75 C two SDs away
    rows = [_row(property="surface_tension", variant="film_interface", unit="mN/m",
                 temperature_C=t, value=v) for t, v in ((25, 30), (25, 32), (75, 33))]  # fmt: skip
    res = of.score(rows)
    by_t = {r["temperature_C"]: r for r in res["penalties"]}
    assert set(by_t) == {"25", "75"}  # the second 25 C replicate folds into the reference
    assert by_t["25"]["d"] == 0
    assert by_t["75"]["d"] == pytest.approx(2 / math.sqrt(2))
    assert by_t["75"]["scoring_sd_source"] == "reference replicates"
    kpi = {k["temperature_C"]: k for k in res["kpis"]}
    w = of.WEIGHTS["surface_tension"]
    assert kpi[75.0]["sigmoid_kpi"] == pytest.approx(w * math.tanh(math.sqrt(2)) ** 2)
    dsp = of.display(res["groups"])
    assert dsp["grid"] == [25.0, 75.0]
    assert not dsp["held"]


def test_score_exclusions():
    rows = [
        _row(property="tensile_strength", variant="peak_true_stress", unit="MPa",
             temperature_C=25, value=5),  # amorphous tensile: crystal only
        _row(property="density", polymer="IPP", variant="bulk", unit="kg/m3",
             temperature_C=25, value=850),  # PE density only
    ]  # fmt: skip
    res = of.score(rows)
    reasons = {r["exclusion_reason"] for r in res["excluded"]}
    assert "Tensile KPI uses crystalline simulations only" in reasons
    assert "PE density scope" in reasons
    assert not res["penalties"]


def test_real_data_matches_source_counts():
    analysis = REPO / "results/analysis"
    if not (analysis / "property_values_wide.csv").exists() or not of.EXPT_CSV.exists():
        pytest.skip("no property table or experimental rows")
    res = of.compute(analysis)
    pe = [r for r in res["display"]["totals"] if r["polymer"] == "PE"]
    assert pe and all(r["property_count"] == 8 for r in pe)
    assert all(0 <= r["sigmoid_display"] <= r["weight_coverage"] + 1e-12 for r in pe)
    assert all(0 <= k["sigmoid_kpi"] <= k["weight_coverage"] + 1e-12 for k in res["kpis"])


def test_tradeoff_scaling_and_ratio():
    ind = [(0, 10.0), (10, 20.0), (20, 30.0)]
    kpi = [(5, 0.1), (15, 0.3), (25, 0.5)]
    tr = of.tradeoff(ind, kpi)
    assert tr["range"] == (5.0, 20.0)
    assert tr["T"][0] == 5 and tr["T"][-1] == 20 and len(tr["T"]) == 16
    for k in ("indicator", "kpi"):
        assert tr[k].min() == pytest.approx(100) and tr[k].max() == pytest.approx(200)
    assert tr["ratio"] == pytest.approx(tr["indicator"] / tr["kpi"])
    assert list(tr["T"][tr["measured_indicator"]]) == [10, 20]


def test_tradeoff_flat_kpi_held_at_100():
    tr = of.tradeoff([(0, 1.0), (10, 2.0)], [(0, 0.2), (10, 0.2)])
    assert tr["flat_kpi"] and (tr["kpi"] == 100).all()


def test_literature_tables_as_published():
    # Landini & O'Donovan 2022 Table 5 (eta), Wang et al. 2021 Table 1 (4.0 M LiFSA/DMC)
    assert dict(of.DISCHARGE_EFFICIENCY)[25] == 85.9 and len(of.DISCHARGE_EFFICIENCY) == 12
    assert dict(of.CONDUCTIVITY) == {25: 3.1, 55: 7.3, 70: 9.9, 90: 14, 100: 16, 120: 19}
