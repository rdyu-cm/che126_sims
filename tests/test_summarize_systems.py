"""scripts/summarize_systems.py: overview rows, D47 pass/fail rendering, missing data."""

import importlib.util
import json
from pathlib import Path

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "summarize_systems.py"


@pytest.fixture(scope="module")
def summ():
    spec = importlib.util.spec_from_file_location("summarize_systems", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _manifest(root: Path, sid: str, **extra) -> None:
    parts = sid.split("_")
    m = {
        "id": sid,
        "polymer": parts[0],
        "resolution": parts[1],
        "n_chains": 40,
        "n_carbons": 240,
        "counts": {"total": {"atoms": 1234}},
        "density_g_cm3": 0.3,
        **extra,
    }
    (root / sid).mkdir(parents=True, exist_ok=True)
    (root / sid / "manifest.yaml").write_text(yaml.safe_dump(m))


def _progress(root: Path, sid: str, stage: str, **report) -> None:
    d = root / sid / stage
    d.mkdir(parents=True, exist_ok=True)
    base = {"system": sid, "stage": stage, "status": "finished", "percent": 100.0, "flags": []}
    (d / "progress.json").write_text(json.dumps({**base, **report}))


def _hold(acf, ratio, drift=False, plateau=8.2, within=False, d47=True, hold_ns=98.2):
    h = {
        "state": "done",
        "hold_ns": hold_ns,
        "msid": {
            "plateau": plateau,
            "reference": [6.7, 6.7],
            "within_reference": within,
            "drift": drift,
            "delta": 0.5,
            "delta_sem": 0.4,
        },
        "ree_acf": {"acf_at_lag": acf, "lag_ns": hold_ns / 2, "t_1e_ns": None},
        "com_msd": {"ratio": ratio},
    }
    if d47:
        h["d47"] = {
            "acf": acf,
            "lag_ns": hold_ns / 2,
            "ratio": ratio,
            "passed": acf < 0.3679 and ratio >= 2.0,
        }
    return h


def _sweep_results(root: Path, sid: str) -> None:
    d = root / sid / "sweep"
    d.mkdir(parents=True)
    res = {
        "generated": "2026-10-28T00:00:00+00:00",
        "run_status": "finished",
        "segments": [
            {"index": 1, "kind": "hold", "stats": {"density": {"mean": 0.8345, "sem": 3e-5}}}
        ],
        "holds": [
            {
                "index": 1,
                "t_c": 25.0,
                "kappa": {"kappa_T_GPa": 1.0, "sem": 0.015},
                "traj": {
                    "available": True,
                    "rg": {"rg_A": {"mean": 31.24, "sem": 0.12}},
                    "c_n": {"plateau": {"mean": 10.27, "sem": 0.08}},
                    "p2": {"t_1e_ps": 122.9},
                    "com_msd": {"diffusive": True, "D_cm2_s": 5.1e-7, "D_err_cm2_s": 2e-10},
                },
            },
            {"index": 2, "t_c": 90.0, "traj": {}},  # missing keys -> dashes
        ],
        "fits": {
            "alpha_V": [{"window_c": [25.0, 160.0], "alpha_V_per_K": 6.9e-4, "err": 3.4e-6}],
            "cp": [{"window_c": [25.0, 160.0], "cp_J_gK": 0.828, "err": 0.0025}],
        },
        "caveats": ["Cp is the classical dH/dT and is not comparable to experiment"],
    }
    (d / "results.json").write_text(json.dumps(res))


@pytest.fixture
def tree(tmp_path):
    systems, runs, ana = tmp_path / "systems", tmp_path / "runs", tmp_path / "analysis"
    # PE UA: prep + extend (D47 PASS, no drift) + sweep running; sweep analysis present
    _manifest(systems, "pe_ua_amorph_n40_c240_s1", growth={"params": {}}, seed=1)
    _progress(runs, "pe_ua_amorph_n40_c240_s1", "prep", hold=_hold(0.47, 0.63, d47=False))
    _progress(runs, "pe_ua_amorph_n40_c240_s1", "extend", hold=_hold(0.16, 2.28))
    _progress(
        runs,
        "pe_ua_amorph_n40_c240_s1",
        "sweep",
        status="running",
        percent=40.0,
        eta="2026-11-03T00:09:33+00:00",
    )
    _progress(runs, "pe_ua_amorph_n40_c240_s1", "sweep_old_unrelaxed_cancelled", status="x")
    _progress(runs, "pe_ua_amorph_n40_c240_s1", "bench_r1t1")
    _sweep_results(ana, "pe_ua_amorph_n40_c240_s1")
    # iPP UA: extend fails D47
    _manifest(systems, "ipp_ua_amorph_n40_c240_s1", growth={"params": {}})
    _progress(runs, "ipp_ua_amorph_n40_c240_s1", "extend", hold=_hold(0.45, 1.05))
    # CG C240: D47 PASS but C_n drift -> not accepted
    _manifest(systems, "pe_cg_amorph_n40_c240_s1", growth={"params": {}})
    _progress(runs, "pe_cg_amorph_n40_c240_s1", "extend", hold=_hold(0.1, 2.6, drift=True))
    # pore from the PE UA box: inherits; no runs at all
    _manifest(
        systems,
        "pe_ua_pore_w5nm_n40_c240_s1",
        pore={"kind": "narrow", "nominal_width_nm": 5.0},
        source={
            "id": "pe_ua_amorph_n40_c240_s1",
            "data_file": "x/pe_ua_amorph_n40_c240_s1/extend/hold_ext_70ns.data",
        },
    )
    # AA from UA with no manifest keys beyond the basics and no runs
    _manifest(systems, "pe_aa_amorph_n40_c240_s1", growth={"params": {}})
    _manifest(
        systems,
        "pe_aa_amorph_n40_c240_s1_from_ua",
        conversion={"method": "ua2aa"},
        source={"id": "pe_ua_amorph_n40_c240_s1", "data_file": "hold_ext_70ns.data"},
    )
    return {"systems": systems, "runs": runs, "analysis": ana, "tmp": tmp_path}


def _render(summ, tree):
    ctx = summ.build_context([tree["runs"]], tree["analysis"], tree["systems"])
    return ctx, summ.render(ctx)


def _system(text: str, sid: str) -> str:
    """The ### subsection of one system in ## Systems."""
    sec = text.split("\n## Systems", 1)[1]
    return sec.split(f"### `{sid}`", 1)[1].split("\n### ", 1)[0].split("\n## ", 1)[0]


def _overview_rows(text: str) -> list[list[str]]:
    sec = text.split("## Overview", 1)[1].split("\n## ", 1)[0]
    rows = [ln for ln in sec.splitlines() if ln.startswith("| ")][1:]
    rows = [[c.strip() for c in ln.strip("|").split(" | ")] for ln in rows]
    for r in rows:
        r[0] = r[0].strip("`")
    return rows


def test_overview_rows_and_order(summ, tree):
    _, text = _render(summ, tree)
    rows = _overview_rows(text)
    ids = [r[0] for r in rows]
    # PE before iPP; CG, UA, AA; bulk before pores; the superseded grown AA box is left out
    assert ids == [
        "pe_cg_amorph_n40_c240_s1",
        "pe_ua_amorph_n40_c240_s1",
        "pe_ua_pore_w5nm_n40_c240_s1",
        "pe_aa_amorph_n40_c240_s1_from_ua",
        "ipp_ua_amorph_n40_c240_s1",
    ]
    ua = rows[1]
    assert ua[1:6] == ["UA", "PE", "bulk", "40 × C240", "1,234"]
    assert ua[6] == "sweep"
    assert ua[7].startswith("running, 40.0%") and ua[7].endswith("ETA 2026-11-03 00:09 UTC")
    assert ua[10] == "sweep"
    assert rows[0][10] == "no"
    sup = text.split("## Superseded", 1)[1].split("##", 1)[0]
    assert "System `pe_aa_amorph_n40_c240_s1`: superseded by" in sup
    assert "Runs of `pe_ua_amorph_n40_c240_s1`: `sweep_old_unrelaxed_cancelled` (x)" in sup


def test_pass_fail_rendering(summ, tree):
    ctx, text = _render(summ, tree)
    rows = {r[0]: r for r in _overview_rows(text)}
    ua = rows["pe_ua_amorph_n40_c240_s1"][8]
    assert ua.startswith("D47 PASS") and "ACF 0.16" in ua and "MSD/⟨R<sub>g</sub>²⟩ 2.28" in ua
    assert "98.2 ns at 500 K" in ua and ua.endswith("accepted")
    # C_n outside the band is information only, the drift is the check
    cn = rows["pe_ua_amorph_n40_c240_s1"][9]
    assert "8.20 vs 6.7 (outside band, info)" in cn and "no drift" in cn
    assert ctx["eq"]["pe_ua_amorph_n40_c240_s1"]["accepted"] is True
    ipp = rows["ipp_ua_amorph_n40_c240_s1"][8]
    assert ipp.startswith("D47 FAIL") and "not accepted" in ipp
    assert ctx["eq"]["ipp_ua_amorph_n40_c240_s1"]["accepted"] is False
    cg = rows["pe_cg_amorph_n40_c240_s1"]
    assert cg[8].startswith("D47 PASS") and "accepted (C<sub>n</sub> drift" in cg[8]
    assert ctx["eq"]["pe_cg_amorph_n40_c240_s1"]["accepted"] is True
    assert "; drift" in cg[9]
    # pore and ua2aa inherit the source's verdict
    assert rows["pe_ua_pore_w5nm_n40_c240_s1"][8].startswith(
        "from `pe_ua_amorph_n40_c240_s1`: D47 PASS"
    )
    assert rows["pe_aa_amorph_n40_c240_s1_from_ua"][8].startswith("from `pe_ua_amorph")


def test_prep_only_and_long_cg(summ, tree):
    _manifest(tree["systems"], "pe_cg_amorph_n40_c1500_s1", n_carbons=1500)
    m = yaml.safe_load(
        (tree["systems"] / "pe_cg_amorph_n40_c1500_s1" / "manifest.yaml").read_text()
    )
    m["n_carbons"] = 1500
    (tree["systems"] / "pe_cg_amorph_n40_c1500_s1" / "manifest.yaml").write_text(yaml.safe_dump(m))
    _progress(tree["runs"], "pe_cg_amorph_n40_c1500_s1", "extend", hold=_hold(0.68, 0.12))
    _manifest(tree["systems"], "pe_ua_amorph_n40_c120_s1")
    _progress(tree["runs"], "pe_ua_amorph_n40_c120_s1", "prep", hold=_hold(0.3, 2.5, d47=False))
    ctx, _ = _render(summ, tree)
    long = ctx["eq"]["pe_cg_amorph_n40_c1500_s1"]
    assert long["accepted"] is True and long["text"].startswith("D47 n/a")
    prep = ctx["eq"]["pe_ua_amorph_n40_c120_s1"]
    assert prep["basis"] == "prep only" and "prep hold only" in prep["text"]


def test_missing_data_and_pending(summ, tree):
    _, text = _render(summ, tree)
    rows = {r[0]: r for r in _overview_rows(text)}
    pore = rows["pe_ua_pore_w5nm_n40_c240_s1"]
    assert pore[6] == "pore" and pore[7] == "not started"
    # analysis table: the hold without data renders dashes, not an error
    sec = _system(text, "pe_ua_amorph_n40_c240_s1").split("**`sweep` analysis**", 1)[1]
    assert "| 90 | — | — | — | — | — | — | — | — | — |" in sec
    assert "| 25 | 0.83450 ± 0.00003 | 1.000 ± 0.015 | 31.24 ± 0.12 |" in sec
    assert "| 25–160 | 6.900 ± 0.034 |" in sec
    assert "Note: C<sub>p</sub> is the classical" in sec
    assert "bench_r1t1" not in text
    pend = text.split("## Pending and known items", 1)[1].split("##", 1)[0]
    assert "`pe_ua_pore_w5nm_n40_c240_s1`: pore not started" in pend
    assert "`pe_aa_amorph_n40_c240_s1_from_ua`: prep not started; sweep not started" in pend
    assert "`pe_ua_amorph_n40_c240_s1`: sweep: running" in pend
    assert "`ipp_ua_amorph_n40_c240_s1`: cool not started; sweep not started" in pend
    assert "pe_aa_amorph_n40_c240_s1:" not in pend  # superseded: not pending


def test_empty_and_broken_inputs(summ, tmp_path):
    (tmp_path / "runs" / "x_ua_y" / "prep").mkdir(parents=True)
    (tmp_path / "runs" / "x_ua_y" / "prep" / "progress.json").write_text("{not json")
    ctx = summ.build_context([tmp_path / "runs"], tmp_path / "none", tmp_path / "none")
    text = summ.render(ctx)
    assert "## Overview" in text and "- Nothing pending." in text
    assert "x_ua_y" not in text  # unreadable report and no manifest: nothing to show


def test_pore_results_generic(summ, tree):
    d = tree["analysis"] / "pe_ua_pore_w5nm_n40_c240_s1" / "pore"
    d.mkdir(parents=True)
    res = {
        "generated": "2026-10-30T00:00:00+00:00",
        "gap_width_nm": 4.8,
        "curves": {"z": [1, 2, 3]},
        "holds": [
            {"t_c": 25.0, "gamma_mN_m": {"mean": 34.4, "sem": 0.4}, "label": "x"},
            {"t_c": 90.0},
        ],
    }
    (d / "results.json").write_text(json.dumps(res))
    _, text = _render(summ, tree)
    sec = _system(text, "pe_ua_pore_w5nm_n40_c240_s1").split("**`pore` analysis**", 1)[1]
    assert "`gap_width_nm`: 4.8" in sec
    assert "| T (°C) | `gamma_mN_m` |" in sec
    assert "| 25 | 34.4 ± 0.4 |" in sec and "| 90 | — |" in sec


def test_multiple_roots_and_cli(summ, tree, tmp_path):
    other = tmp_path / "rog"
    _progress(other, "ipp_ua_amorph_n40_c240_s1", "extend", steps_done=10, hold=_hold(0.1, 2.5))
    out = tmp_path / "out" / "summary.md"
    rc = summ.main(
        [
            "--runs", str(tree["runs"]),
            "--runs", str(other),
            "--analysis", str(tree["analysis"]),
            "--systems", str(tree["systems"]),
            "--out", str(out),
            "--guide", str(tmp_path / "missing_guide.md"),
        ]
    )  # fmt: skip
    assert rc == 0
    text = out.read_text()
    assert "## Property guide" not in text  # missing guide: skipped
    row = next(r for r in _overview_rows(text) if r[0] == "ipp_ua_amorph_n40_c240_s1")
    assert row[8].startswith("D47 PASS")  # the report with more steps done wins


def test_classify_stage(summ):
    assert summ.classify_stage("pore_relax") == ("pore_relax", False)
    assert summ.classify_stage("pore_relax_old_20ns_box") == ("pore_relax", True)
    assert summ.classify_stage("pore_old_20ns_box_cancelled") == ("pore", True)
    assert summ.classify_stage("sweep_d47") == ("sweep", False)
    assert summ.classify_stage("prep_timeout12h") == ("prep", True)
    assert summ.classify_stage("bench_r1t1") == (None, False)
    assert summ.classify_stage("smoke_gpu") == (None, False)


def test_latest_prefers_the_main_stage_run(summ):
    """Single-hold `pore_<T>C` runs (started later) never replace the main `pore` run;
    kinds without a main-named run (tensile_<T>C, hole_free) keep the last one."""
    runs = [
        {"dir": d, "kind": summ.classify_stage(d)[0]}
        for d in ("pore", "pore_55C", "pore_140C", "tensile_25C", "tensile_90C", "hole_free")
    ]
    assert summ.latest(runs, "pore")["dir"] == "pore"
    assert summ.latest(runs[1:], "pore")["dir"] == "pore_140C"
    assert summ.latest(runs, "tensile")["dir"] == "tensile_90C"
    assert summ.latest(runs, "hole")["dir"] == "hole_free"
    assert summ.latest(runs, "sweep") is None
    order = sorted({"pore_110C": 0, "pore_75C": 0, "pore_relax": 0, "pore": 0}.items(),
                   key=summ._stage_order)  # fmt: skip
    assert [k for k, _ in order] == ["pore", "pore_75C", "pore_110C", "pore_relax"]


def test_guide_appended_and_d47_stop(summ, tree, tmp_path):
    # an extension cancelled after its D47 pass counts as done (not pending)
    _progress(
        tree["runs"],
        "ipp_ua_amorph_n40_c240_s1",
        "extend",
        status="cancelled/killed?",
        percent=50.0,
        hold=_hold(0.19, 2.06),
    )
    guide = tmp_path / "guide.md"
    guide.write_text("## Property guide: test\n\n1. **Density.**\n")
    out = tmp_path / "s.md"
    summ.main(
        [
            "--runs", str(tree["runs"]),
            "--analysis", str(tree["analysis"]),
            "--systems", str(tree["systems"]),
            "--guide", str(guide),
            "--out", str(out),
        ]
    )  # fmt: skip
    text = out.read_text()
    assert text.rstrip().endswith("1. **Density.**")
    row = next(r for r in _overview_rows(text) if r[0] == "ipp_ua_amorph_n40_c240_s1")
    assert row[6] == "cool" and row[7] == "not started (extend done)"
    pend = text.split("## Pending and known items", 1)[1].split("##", 1)[0]
    assert "extend:" not in pend


def test_eta_converted_to_utc(summ):
    assert summ.utc("2026-11-02T16:09:33-08:00") == "2026-11-03 00:09 UTC"
    assert summ.utc(None) == "—"


def test_validity_section(summ, tree):
    _, text = _render(summ, tree)
    sec = text.split("## Physical validity by system", 1)[1].split("\n## ", 1)[0]
    assert "scripts/validity.py" in sec and "docs/experiment_comparison.md" in sec
    rows = {
        r.split(" | ")[0].strip("| `"): [c.strip() for c in r.strip("|").split(" | ")]
        for r in sec.splitlines()
        if r.startswith("| `")
    }
    ua = rows["pe_ua_amorph_n40_c240_s1"]
    assert ua[4] == "no"  # UA Cp: not meaningful
    assert ua[5] == "comp"  # 500 K chain size: D47 passed
    assert ua[6] == "todo"  # sweep T chain size: no hold COM MSD in results.json
    assert ua[7] == "corr"  # UA segmental dynamics: time mapping
    ipp = rows["ipp_ua_amorph_n40_c240_s1"]
    assert ipp[5] == "trend!"  # D47 failed: not accepted, flagged
    assert "pe_aa_amorph_n40_c240_s1" not in rows  # superseded
    assert "<details>" in sec and "not yet computed" in sec


def test_notation(summ):
    n = summ.notation
    assert n("C_n plateau, R_ee, κ_T, α_V, D_COM, χ²_red") == (
        "C<sub>n</sub> plateau, R<sub>ee</sub>, κ<sub>T</sub>, α<sub>V</sub>,"
        " D<sub>COM</sub>, χ²<sub>red</sub>"
    )
    assert n("MSD/⟨Rg²⟩ 2.3; MSD/Rg2 0.9; Cp, τ_ee") == (
        "MSD/⟨R<sub>g</sub>²⟩ 2.3; MSD/R<sub>g</sub>² 0.9; C<sub>p</sub>, τ<sub>ee</sub>"
    )
    # code spans, link targets and tags untouched; leftover identifiers become code
    assert n("reads `../extend/hold_ext_60ns.data` (C_n)") == (
        "reads `../extend/hold_ext_60ns.data` (C<sub>n</sub>)"
    )
    assert n("[`a_b`](convergence/pe_cg_x.png)") == "[`a_b`](convergence/pe_cg_x.png)"
    assert n("from pe_ua_amorph_n40_c240_s1: ok; diffuse_25C.") == (
        "from `pe_ua_amorph_n40_c240_s1`: ok; `diffuse_25C`."
    )
    assert n("C240H482, D47, 3-CH2") == "C240H482, D47, 3-CH<sub>2</sub>"
    assert n(n("C_n")) == n("C_n")  # idempotent


def _outside_code(line: str) -> str:
    import re

    return "".join(re.split(r"(`[^`]*`|\]\([^)]*\)|</?[A-Za-z]+>)", line)[0::2])


def test_render_has_no_raw_subscripts_and_consistent_tables(summ, tree):
    _, text = _render(summ, tree)
    lines = text.splitlines()
    assert not [ln for ln in lines if "_" in _outside_code(ln)]
    width = None
    for ln in lines:
        if ln.startswith("|"):
            n = len(ln.replace("\\|", "").strip().strip("|").split("|"))
            assert width in (None, n), ln
            width = n
        else:
            width = None


def test_systems_section_layout(summ, tree):
    _, text = _render(summ, tree)
    heads = [h.split("\n", 1)[0] for h in text.split("\n## ")[1:]]
    assert heads == [
        "Overview",
        "Physical validity by system",
        "Pending and known items",
        "Superseded (kept, not used)",
        "Systems",
    ]
    assert "## Measured properties" not in text and "## Per-system details" not in text
    sec = text.split("\n## Systems", 1)[1]
    ids = [h.split("`")[1] for h in sec.split("\n### ")[1:]]
    # overview order, superseded systems last and marked
    assert ids == [
        "pe_cg_amorph_n40_c240_s1",
        "pe_ua_amorph_n40_c240_s1",
        "pe_ua_pore_w5nm_n40_c240_s1",
        "pe_aa_amorph_n40_c240_s1_from_ua",
        "ipp_ua_amorph_n40_c240_s1",
        "pe_aa_amorph_n40_c240_s1",
    ]
    assert "### `pe_aa_amorph_n40_c240_s1` (superseded)" in sec
    # one abbreviation list, before the first system, only for symbols that are used
    assert sec.count("**Abbreviations") == 1
    abbr = sec.split("\n### ", 1)[0]
    assert "**ρ**: mass density" in abbr and "**C<sub>p</sub>**" in abbr
    assert "**γ**" not in abbr and "**E<sub>app</sub>**" not in abbr  # no pore/tensile data
    tables = [ln for ln in sec.split("<details>")[0].splitlines() if ln.startswith("| ")]
    assert "**comp**" in abbr and "**no**" in abbr  # validity codes that are used
    assert "**n/a**" not in abbr or any(" n/a |" in ln for ln in tables)
    ua = _system(text, "pe_ua_amorph_n40_c240_s1")
    assert ua.lstrip().startswith("PE UA, bulk amorphous box, 40 chains × C240, 1,234 united")
    rows = {
        r.strip("|").split(" | ")[0].strip(): [c.strip() for c in r.strip().strip("|").split(" | ")]
        for r in ua.split("<details>", 1)[0].splitlines()
        if r.startswith("| ") and not r.startswith("| Property")
    }
    assert rows["ρ (g/cm³)"] == [
        "ρ (g/cm³)", "0.83450 ± 0.00003", "—", "—", "—", "—", "comp", "`sweep`"
    ]  # fmt: skip
    assert rows["κ<sub>T</sub> (GPa⁻¹)"][1] == "1.000 ± 0.015"
    assert rows["α<sub>V</sub> (10⁻⁴ K⁻¹)"][5] == "25–160 °C: 6.900 ± 0.034"
    assert rows["C<sub>p</sub>, classical (J g⁻¹ K⁻¹)"][6] == "no"  # UA Cp not meaningful
    assert rows["D<sub>COM</sub> (cm²/s)"][1] == "5.1e-07 ± 2e-10"
    assert rows["500 K equilibration (D47)"][5].startswith("D47 PASS")
    assert rows["C<sub>n</sub> plateau, 500 K (D37)"][5] == "500 K: 8.20 (melt 6.7)"
    # the old details and analysis tables are kept in the collapsed block
    det = ua.split("<details><summary>Full analysis tables and checks</summary>", 1)[1]
    assert "**Provenance**" in det and "**Stages**" in det and "</details>" in det
    assert "| 25 | 0.83450 ± 0.00003 | 1.000 ± 0.015 | 31.24 ± 0.12 |" in det
    # a system without own results: one line instead of a table
    pore = _system(text, "pe_ua_pore_w5nm_n40_c240_s1")
    assert "No analysed properties yet; pending: pore not started." in pore
    assert "| Property" not in pore and "| Kind | Gap (nominal)" in pore


def test_hold_and_tensile_rows(summ, tree):
    sid = "pe_ua_amorph_n40_c240_s1"
    d = tree["analysis"] / sid
    (d / "diffuse_160C").mkdir()
    (d / "diffuse_160C" / "results.json").write_text(
        json.dumps(
            {
                "t_c": 160.0,
                "t_k": 433.15,
                "stats": {"density": {"mean": 0.7596, "sem": 5e-5}},
                "traj": {
                    "com_msd": {"diffusive": True, "D_cm2_s": 6.1e-7, "D_err_cm2_s": 6e-9},
                    "relaxation": {"ree": {"t_1e_ps": 16800.0}, "rouse": [{"p": 1}]},
                },
            }
        )
    )
    (d / "extend").mkdir()
    (d / "extend" / "results.json").write_text(
        json.dumps({"t_c": 226.85, "t_k": 500.0, "traj": {"rg": {"rg_A": {"mean": 27.3}}}})
    )
    (d / "tensile_25C").mkdir()
    run = {
        "t_c": 25.0,
        "rate_per_s": 1e8,
        "summary": {"E_MPa": {"mean": -54.77, "sd": 37.2}, "nu_run": {"mean": 0.502, "sd": 0.002}},
        "axes": [{"axis": "x", "E_MPa": -71.9, "E_err_MPa": 73.4}],
    }
    (d / "tensile_25C" / "results.json").write_text(json.dumps({"runs": [run]}))
    _, text = _render(summ, tree)
    ua = _system(text, sid)
    table = ua.split("<details>", 1)[0]
    assert "| D<sub>COM</sub> (cm²/s), long hold (D53) | — | — | — | 6.1e-07 ± 6e-09 |" in table
    assert "| τ<sub>ee</sub>, end-to-end vector 1/e time (ns), long hold (D53) |" in table
    assert "| 16.8 |" in table and "not reached" in table  # τ_1 without a 1/e time
    assert (
        "| R<sub>g</sub> (Å), 500 K hold | — | — | — | — | 500 K: 27.30 | comp | `extend` |"
        in table
    )
    assert "| E<sub>app</sub> (MPa), 10⁸ s⁻¹, mean ± SD | -54.8 ± 37.2 |" in table
    assert "`tensile_25C` |" in table
    det = ua.split("<details>", 1)[1]
    assert "**`tensile_25C` analysis**" in det and "| x | — | -71.9 ± 73 |" in det
    assert "**`diffuse_160C` analysis**" in det
    abbr = text.split("\n## Systems", 1)[1].split("\n### ", 1)[0]
    assert "**E<sub>app</sub>**" in abbr and "**SD**" in abbr and "**τ<sub>ee</sub>**" in abbr
    assert "**long hold (D53)**" in abbr


def test_crystal_pipeline(summ, tree):
    """D59 crystals (manifest `crystal` block): crystal holds and tensile runs, no 500 K melt."""
    sid = "pe_cg_crystal_7x10x27_s1"
    _manifest(tree["systems"], sid, crystal={"repeats": {"na": 7, "nb": 10, "nz": 27}})
    _progress(tree["runs"], sid, "crystal")
    _progress(tree["runs"], sid, "crystal_fine_a")
    _progress(tree["runs"], sid, "tensile_25C")
    hold = {"done": True, "stable": True, "order": {"fraction": {"mean": 0.999, "sd": 1e-4}}}
    for stage, ts in (("crystal", (25.0, 160.0)), ("crystal_fine_a", (35.0,))):
        d = tree["analysis"] / sid / stage
        d.mkdir(parents=True)
        holds = [
            {**hold, "t_set_c": t, "cell": {"density": {"mean": 0.9 - t / 1e3, "sem": 3e-5}}}
            for t in ts
        ]
        res = {"holds": holds, "expansion": {"holds": list(ts), "volume_A3": {"alpha_per_K": 6.1e-4, "se": 2e-5}}}  # fmt: skip
        (d / "results.json").write_text(json.dumps(res))
    ctx, text = _render(summ, tree)
    eq = ctx["eq"][sid]
    assert eq["accepted"] is True and eq["basis"] == "crystal"
    assert eq["text"] == "crystal (no 500 K melt): 3/3 holds stable, 25–160 °C"
    row = {r[0]: r for r in _overview_rows(text)}[sid]
    assert row[3] == "crystal" and row[6] == "done"
    pend = text.split("## Pending and known items", 1)[1].split("##", 1)[0]
    assert sid not in pend  # no prep / sweep / 500 K verdict expected
    sec = _system(text, sid)
    assert "periodic crystal of straight stems (7×10×27 cell repeats, D59)" in sec
    table = sec.split("<details>", 1)[0]
    assert "| ρ (g/cm³) | 0.87500 ± 0.00003 | — | — | 0.74000 ± 0.00003 | 35 °C: 0.86500" in table
    assert "500 K equilibration" not in table
    assert "| 25 | yes | 0.999 | 0.87500 ± 0.00003 |" in sec
    assert "Pore analysis" not in sec and "Sweep analysis: not analysed yet" not in sec
    # validity: crystal rules (ρ vs the Busing cell, α_V trend, the rest n/a or not meaningful)
    vrow = next(ln for ln in text.split("## Physical validity", 1)[1].splitlines() if sid in ln)
    assert vrow == (
        f"| `{sid}` | comp | trend | n/a | no | n/a | n/a | n/a | n/a | n/a | n/a | todo | n/a"
        " | n/a | n/a |"
    )
    assert "| comp | `crystal`" in table
    # an unstable hold: not accepted, named in the verdict
    res = json.loads((tree["analysis"] / sid / "crystal" / "results.json").read_text())
    res["holds"][1]["stable"] = False
    (tree["analysis"] / sid / "crystal" / "results.json").write_text(json.dumps(res))
    ctx, _ = _render(summ, tree)
    assert ctx["eq"][sid]["accepted"] is False
    assert ctx["eq"][sid]["text"].endswith("2/3 holds stable, 25–160 °C; unstable at 160 °C")
