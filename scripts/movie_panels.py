"""Presentation movie frames: an OVITO molecule render beside matplotlib plots that show how
a property is extracted from the same trajectory and what it has to pass.

    uv run --frozen python scripts/movie_panels.py CLIP [--stills] [--out DIR] [--fps N]

Inputs, both under <out>/<clip>/ (default <out>: results/presentation/renders/movies/):

- data/series.npz from scripts/movie_data.py (the clip's frame times and per-frame data);
- bare/ (or bare_stills/ with --stills) from ``render_movies.py CLIP --bare --size 1080 1080``:
  the molecules alone on a transparent background.

Output: <out>/<clip>/panels[_stills]/<clip>_NNNN.png (1920 x 1080) and, without --stills,
<out>/<clip>/<clip>_panels.mp4 (ffmpeg). Plots show measured values only, no fitted curves.

Clips:

- pres_melt_500K: the D47 equilibration test of the 500 K melt (CG PE C240, 40 chains), the
  20 ns hold and its 60 ns extension as one trajectory. At movie time t, both D47 quantities
  are computed from the hold so far, exactly as ``sepsim analyze`` does for the whole hold
  (every time origin, lags up to half the trajectory): (a) the end-to-end vector ACF, which
  must be below 1/e at lag t/2; (b) the chain COM MSD over <Rg^2>, which must be >= 2 at
  lag t/2. The axes are fixed to the full 80 ns hold.
- pres_pore_gamma: the surface tension of the 40-chain 5 nm slit pore over the 25 -> 160 C
  sweep: gamma vs T as a line in sweep order, one point per segment (the windowed mean +- SEM
  of gamma = (Lz/2) [Pzz - (Pxx + Pyy)/2] from the pore results.json, checked against the
  movie's own thermo rows), the current segment open while its window fills (100 ps block
  SEM, as sepsim analyze pore), and the set-point T vs sweep time below.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import Normalize
from matplotlib.patches import FancyBboxPatch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
W, H, DPI = 1920, 1080, 100  # frame size (px) and the matplotlib dpi that gives it
PASS, FAIL, GREY = "#009E73", "#D55E00", "#8c8c8c"  # Okabe-Ito green / vermillion
CG = "#0072B2"
D47_ACF = float(np.exp(-1.0))  # sepsim.progress D47 thresholds
D47_MSD_RG2 = 2.0
PORE = "pe_cg_pore_w5nm_n40_c240_s1"
BULK = "pe_cg_amorph_n40_c240_s1"
P2_RANGE = (-0.5, 1.0)  # render_movies.py's p2 colour range
MOB_RANGE = (0.0, 40.0)  # render_movies.py's mobility colour range (Å)
MOB_LABEL = "bead displacement over 1 ns (Å)"
BLOCK_ROWS = 100  # 100 ps block means for the SEM, as sepsim analyze (D55)

plt.rcParams.update(
    {
        "font.family": "sans-serif",
        "font.sans-serif": ["DejaVu Sans"],
        "font.size": 15,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.linewidth": 1.2,
        "axes.titlesize": 17,
        "axes.titleweight": "bold",
        "axes.titlelocation": "left",
        "axes.labelsize": 15,
        "xtick.labelsize": 13,
        "ytick.labelsize": 13,
        "legend.frameon": False,
        "legend.fontsize": 13,
    }
)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("clip", choices=list(CLIPS))
    ap.add_argument("--stills", action="store_true", help="the --stills bare renders only")
    ap.add_argument("--out", type=Path, help="default: results/presentation/renders/movies/")
    ap.add_argument("--fps", type=int, default=20)
    return ap.parse_args(argv)


# ---- D47 (pres_melt_500K) ----


def d47_curves(s, n: int):
    """The D47 quantities from the first ``n`` DCD frames: lags (ns), end-to-end ACF and
    COM MSD / <Rg^2>, every time origin, lags up to n // 2 (sepsim.analysis.chain)."""
    from sepsim.analysis.chain import com_msd_over_rg2, end_to_end_autocorrelation

    t = s["msd_t_ns"]
    dt = float(t[1] - t[0])
    lag, acf = end_to_end_autocorrelation(s["d47_ree_A"][:n], dt)
    *_, mlag, msd = com_msd_over_rg2(s["d47_com_A"][:n], s["d47_rg2_A2"][:n], dt, curve=True)
    rg2 = float(np.mean(s["d47_rg2_A2"][:n]))
    return lag, acf, mlag, msd / rg2


def d47_prepare(s):
    """Per movie frame: the hold-so-far curves and the two test values; the full-hold curves;
    the first hold length at which both pass (scanned on a 0.5 ns grid)."""
    t_all = s["msd_t_ns"]
    frames = []
    for t in s["t_ns"]:
        n = int(np.searchsorted(t_all, t, side="right"))
        frames.append(d47_curves(s, n) if n >= 20 else None)
    full = d47_curves(s, len(t_all))
    grid = np.arange(1.0, t_all[-1] + 1e-9, 0.5)
    acf_t, msd_t = [], []
    for t in grid:
        _, a, _, m = d47_curves(s, int(np.searchsorted(t_all, t, side="right")))
        acf_t.append(a[-1])
        msd_t.append(m[-1])
    acf_t, msd_t = np.array(acf_t), np.array(msd_t)
    ok = (acf_t < D47_ACF) & (msd_t >= D47_MSD_RG2)
    # the first hold length from which the test keeps passing
    t_pass = None
    if ok[-1]:
        k = len(ok) - 1
        while k > 0 and ok[k - 1]:
            k -= 1
        t_pass = float(grid[k])
    return {"frames": frames, "full": full, "grid": grid, "ok": ok, "t_pass": t_pass}


def badge(ax, text, ok, size=14):
    """Pass/fail tag on the panel's title row, right-aligned."""
    color = PASS if ok else FAIL
    ax.text(
        1.0,
        1.035,
        ("✔  " if ok else "✘  ") + text,
        transform=ax.transAxes,
        ha="right",
        va="bottom",
        fontsize=size,
        color="white",
        fontweight="bold",
        bbox={"boxstyle": "round,pad=0.35", "fc": color, "ec": "none"},
    )


def molecules(fig, mol, cmap, vmax, label, caption, vmin=0.0, left=0.5):
    """The molecule render on the left (``left``: its width, a fraction of the frame) with
    a horizontal colour bar (none without ``cmap``) and a caption line."""
    ax_m = fig.add_axes([0.0, 0.13, left, 0.85])
    ax_m.imshow(mol)
    ax_m.set_axis_off()
    fig.text(0.03, 0.035, caption, fontsize=20)
    if cmap is None:
        return
    cax = fig.add_axes([0.06, 0.135, 0.36, 0.018])
    cb = fig.colorbar(
        plt.cm.ScalarMappable(Normalize(vmin, vmax), cmap), cax=cax, orientation="horizontal"
    )
    cb.set_label(label, fontsize=13)
    cb.ax.tick_params(labelsize=12)


def banner(fig, text, color, x0=0.58, width=0.39):
    """The status line at the top right."""
    fig.patches.append(
        FancyBboxPatch(
            (x0, 0.905),
            width,
            0.06,
            boxstyle="round,pad=0.004",
            transform=fig.transFigure,
            fc=color,
            ec="none",
            alpha=0.12,
        )
    )
    fig.text(
        x0 + width / 2,
        0.935,
        text,
        ha="center",
        va="center",
        fontsize=20,
        fontweight="bold",
        color=color,
    )


def frame_d47(fig, k, s, prep, mol):
    t = float(s["t_ns"][k])
    t_end = float(s["msd_t_ns"][-1])
    lag_max = 0.5 * t_end
    cur = prep["frames"][k]
    acf_v = ratio_v = float("nan")
    if cur is not None:
        lag, acf, lagm, ratio = cur
        acf_v, ratio_v = float(acf[-1]), float(ratio[-1])
    flag = cur is not None and acf_v < D47_ACF
    flag2 = cur is not None and ratio_v >= D47_MSD_RG2

    molecules(
        fig,
        mol,
        "viridis",
        150.0,
        "bead displacement since t = 0 (Å)",
        f"CG PE C240 · 40 chains · 500 K      t = {t:.1f} ns",
    )

    # hold timeline: where the test passes
    ax_t = fig.add_axes([0.555, 0.06, 0.415, 0.06])
    ax_t.set_xlim(0, t_end)
    ax_t.set_ylim(0, 1)
    grid, ok = prep["grid"], prep["ok"]
    done = grid <= t
    for g, o in zip(grid[done], ok[done]):
        ax_t.axvspan(g - 0.5, g, ymin=0.25, ymax=0.75, color=PASS if o else FAIL, lw=0)
    ax_t.axvspan(0, t_end, ymin=0.25, ymax=0.75, fc="none", ec="#555555", lw=1.2)
    ax_t.plot([t], [0.5], marker="v", ms=12, color="black", clip_on=False, transform=ax_t.transData)
    ax_t.set_yticks([])
    for sp in ("left", "top", "right"):
        ax_t.spines[sp].set_visible(False)
    ax_t.set_xticks([0, 20, 40, 60, 80])
    ax_t.tick_params(labelsize=12)
    ax_t.set_xlabel("hold length t (ns)   ·   bar: result for a hold of that length", fontsize=12)

    # (a) end-to-end ACF
    full_ratio = prep["full"][3]  # fixes the (b) y axis for the whole movie
    ax_a = fig.add_axes([0.58, 0.515, 0.39, 0.29])
    if cur is not None:
        ax_a.plot(lag, acf, color=CG, lw=3)
        ax_a.plot([lag[-1]], [acf_v], "o", ms=11, mfc="white", mec="black", mew=2, zorder=5)
        ax_a.axvline(lag[-1], color="black", ls="--", lw=1.3)
        near_end = lag[-1] > 0.8 * lag_max
        ax_a.text(
            lag[-1],
            0.93,
            "lag = t/2 " if near_end else " lag = t/2",
            fontsize=12,
            va="bottom",
            ha="right" if near_end else "left",
        )
    ax_a.axhline(D47_ACF, color=GREY, ls=":", lw=2)
    ax_a.text(lag_max, D47_ACF + 0.02, "1/e  ", ha="right", va="bottom", color=GREY, fontsize=13)
    ax_a.set_xlim(0, 1.02 * lag_max)
    ax_a.set_ylim(-0.05, 1.0)
    ax_a.set_ylabel("⟨R(0)·R(τ)⟩ / ⟨R²⟩")
    ax_a.set_title("(a) end-to-end vector change", pad=12)
    if cur is not None:
        badge(ax_a, f"ACF(t/2) = {acf_v:.2f}  {'<' if flag else '≥'} 1/e", flag)

    # (b) COM MSD / Rg^2
    ax_b = fig.add_axes([0.58, 0.215, 0.39, 0.205])
    if cur is not None:
        ax_b.plot(lagm, ratio, color=CG, lw=3)
        ax_b.plot([lagm[-1]], [ratio_v], "o", ms=11, mfc="white", mec="black", mew=2, zorder=5)
        ax_b.axvline(lagm[-1], color="black", ls="--", lw=1.3)
    ax_b.axhline(D47_MSD_RG2, color=GREY, ls=":", lw=2)
    ax_b.text(0.4, D47_MSD_RG2 + 0.06, "2 ⟨Rg²⟩", va="bottom", color=GREY, fontsize=13)
    ax_b.set_xlim(0, 1.02 * lag_max)
    ax_b.set_ylim(0, 1.1 * max(float(full_ratio.max()), D47_MSD_RG2))
    ax_b.set_xlabel("lag τ (ns)")
    ax_b.set_ylabel("COM MSD / ⟨Rg²⟩")
    ax_b.set_title("(b) distance change in COM", pad=12)
    if cur is not None:
        badge(ax_b, f"MSD(t/2) = {ratio_v:.2f} ⟨Rg²⟩  {'≥' if flag2 else '<'} 2", flag2)

    # verdict
    if cur is not None:
        ok_now = flag and flag2
        msg = "equilibrated" if ok_now else "not equilibrated"
        if ok_now and prep["t_pass"] is not None and t >= prep["t_pass"]:
            msg += f"  (holds from t = {prep['t_pass']:.0f} ns)"
        banner(fig, msg, PASS if ok_now else FAIL)


# ---- temperature sweeps (pres_pore_gamma, pres_anneal_up) ----


def window_mean(g):
    """Mean and SEM (100 ps block means, sepsim.analysis.stats.timeseries_mean) of a
    window; SEM NaN while there are fewer than 3 blocks."""
    from sepsim.analysis.stats import DegenerateSeries, timeseries_mean

    if len(g) < 3 * BLOCK_ROWS:
        return float(np.mean(g)) if len(g) else float("nan"), float("nan")
    try:
        m = timeseries_mean(g, block=BLOCK_ROWS)
    except DegenerateSeries:
        return float(np.mean(g)), float("nan")
    return float(m.mean), float(m.sem)


def sweep_segments(results: Path, names, t, y, seg, stat: str, tol: float):
    """Segment bounds and analysis windows (ns from the sweep start) and each segment's
    ``stat`` (mean, SEM) from a sweep results.json; checks that the movie's windowed means
    of the thermo rows ``y`` (times ``t``, segment index ``seg``) match it within ``tol``."""

    r = json.loads(results.read_text())
    conv = {c["name"]: c for c in r["convergence"]}
    pts = {p["name"]: p for p in r["segments"]}
    names = [str(n) for n in names]
    off = conv[names[0]]["t_start_ps"] / 1000.0
    out = []
    for j, n in enumerate(names):
        c, p = conv[n], pts[n]
        w0, w1 = (np.array(c["window"]) / 1000.0 - off).tolist()
        mean, sem = p["stats"][stat]["mean"], p["stats"][stat]["sem"]
        sel = (seg == j) & (t >= w0 - 1e-9) & (t <= w1 + 1e-9)
        if abs(y[sel].mean() - mean) > tol:
            raise SystemExit(f"{n}: window mean {y[sel].mean():.6g} != results.json {mean:.6g}")
        out.append(
            {
                "name": n,
                "kind": p["kind"],
                "T_c": float(p["t_set_c"]),
                "t0": c["t_start_ps"] / 1000.0 - off,
                "t1": c["t_end_ps"] / 1000.0 - off,
                "w0": w0,
                "w1": w1,
                "mean": mean,
                "sem": sem,
            }
        )
    return out


def sweep_now(segs, t: float, tt_all, y_all, seg_all):
    """The current segment at movie time ``t``, whether its window has started ("done" once
    the segment is complete) and the windowed mean, SEM of its rows so far."""
    j = next((i for i, sg in enumerate(segs) if t <= sg["t1"] + 1e-9), len(segs) - 1)
    sg = segs[j]
    sel = seg_all == j
    tt, yy = tt_all[sel], y_all[sel].astype(float)
    win = (tt <= t + 1e-9) & (tt >= sg["w0"] - 1e-9)
    mean, sem = window_mean(yy[win]) if win.any() else (float("nan"), float("nan"))
    live = "done" if t >= sg["t1"] - 1e-6 else bool(win.any())
    return j, sg, live, mean, sem


def per_temperature(segs, j, sg, live, mean, sem):
    """One point per temperature in sweep order (a step at a hold's temperature is left out:
    the hold's longer window replaces it): the finished ones (T, mean, SEM) and, if its
    window has started, the current segment's (T, mean, SEM) or None."""
    hold_t = {p["T_c"] for p in segs if p["kind"] == "hold"}

    def shown(p):
        return p["kind"] == "hold" or p["T_c"] not in hold_t

    finished = live == "done"  # the movie's last frame: the segment is complete
    done = [(p["T_c"], p["mean"], p["sem"]) for p in segs[: j + finished] if shown(p)]
    cur = None
    if live and not finished and shown(sg):
        cur = (sg["T_c"], mean, sem if np.isfinite(sem) else 0.0)
    return done, cur


def value_line(ax, done, cur, scale=1.0):
    """The per-temperature values as a line with SEM bars, the current one open."""
    pts = done + ([cur] if cur else [])
    if pts:
        x, y, e = (np.array(v, float) for v in zip(*pts))
        ax.errorbar(x, y * scale, e * scale, fmt="-o", color=CG, lw=2.5, ms=7, capsize=2)
    if cur:
        ax.plot([cur[0]], [cur[1] * scale], "o", mfc="white", mec=CG, ms=10, mew=2.5, zorder=5)


def tag(ax, text, y=1.02):
    """A value tag above the plot, right-aligned."""
    ax.text(
        1.0,
        y,
        text,
        transform=ax.transAxes,
        ha="right",
        va="bottom",
        fontsize=14,
        color="white",
        fontweight="bold",
        bbox={"boxstyle": "round,pad=0.35", "fc": CG, "ec": "none"},
    )


def sweep_timeline(fig, segs, t, sg, x0=0.58, width=0.39):
    """Set-point T vs sweep time below the plots, done in black."""
    ax_t = fig.add_axes([x0, 0.055, width, 0.07])
    tb = np.concatenate([[p["t0"], p["t1"]] for p in segs])
    tv = np.repeat([p["T_c"] for p in segs], 2)
    ax_t.plot(tb, tv, color="#c8c8c8", lw=2)
    d = tb <= t
    ax_t.plot(np.append(tb[d], t), np.append(tv[d], sg["T_c"]), color="black", lw=2)
    ax_t.plot([t], [sg["T_c"]], "o", color="black", ms=7)
    ax_t.set_xlim(0, segs[-1]["t1"])
    ax_t.set_ylim(15, 170)
    ax_t.set_yticks([25, 160])
    ax_t.tick_params(labelsize=12)
    ax_t.set_ylabel("T (°C)", fontsize=12)
    ax_t.set_xlabel("sweep time (ns)", fontsize=12)


def segment_banner(fig, sg):
    banner(fig, f"T = {sg['T_c']:.0f} °C  ({'hold' if sg['kind'] == 'hold' else 'step'})", CG)


def gamma_prepare(s):
    segs = sweep_segments(
        ROOT / "results/analysis" / PORE / "pore/results.json",
        s["seg_names"],
        s["g_raw_t_ns"],
        s["g_raw"].astype(float),
        s["g_raw_seg"],
        "gamma",
        1e-3,
    )
    lz = None
    for line in (ROOT / "systems" / PORE / "data.lmp").read_text().splitlines()[:30]:
        if line.rstrip().endswith("zlo zhi"):
            lo, hi = map(float, line.split()[:2])
            lz = hi - lo
    return {"segs": segs, "depth_max_nm": (lz - 50.0) / 20.0}


def frame_gamma(fig, k, s, prep, mol):
    t = float(s["t_ns"][k])
    segs = prep["segs"]
    j, sg, live, mean, sem = sweep_now(segs, t, s["g_raw_t_ns"], s["g_raw"], s["g_raw_seg"])
    molecules(
        fig,
        mol,
        "magma",
        prep["depth_max_nm"],
        "depth from the film mid-plane (nm)",
        f"CG PE C240 · 40 chains · 5 nm slit pore      t = {t:.1f} ns",
    )
    segment_banner(fig, sg)
    ax = fig.add_axes([0.58, 0.215, 0.39, 0.62])
    done, cur = per_temperature(segs, j, sg, live, mean, sem)
    value_line(ax, done, cur)
    last = cur or (done[-1] if done else None)
    if last:
        tag(ax, f"γ = {last[1]:.1f} ± {last[2]:.1f} mN/m" if last[2] else f"γ = {last[1]:.1f} mN/m")
    ax.set_xlim(20, 165)
    ax.set_ylim(20, 42)
    ax.set_xlabel("T (°C)")
    ax.set_ylabel("γ (mN/m)")
    sweep_timeline(fig, segs, t, sg)


# ---- density and thermal expansion (pres_anneal_up) ----


def density_prepare(s):
    """The sweep segments with their density (verified against the thermo rows), and each
    segment's kappa_T and Rg (mean, SEM) from the same results.json (holds and steps)."""

    results = ROOT / "results/analysis" / BULK / "sweep/results.json"
    segs = sweep_segments(
        results,
        s["seg_names"],
        s["raw_t_ns"],
        s["rho_raw"].astype(float),
        s["raw_seg"],
        "density",
        1e-6,
    )
    r = json.loads(results.read_text())
    index = {p["name"]: p["index"] for p in r["segments"]}
    by_index = {h["index"]: h for h in r["holds"] + r["steps"]}
    for sg in segs:
        h = by_index[index[sg["name"]]]
        sg["kappa"] = (h["kappa"]["kappa_T_GPa"], h["kappa"]["sem"])
    return {"segs": segs, "rg": long_hold_rg()}


def long_hold_rg():
    """Equilibrium Rg from the long (diffuse) holds that pass the melt clip's two tests at
    half the hold: end-to-end ACF < 1/e and COM MSD >= 2 <Rg^2>. The sweep's own Rg is not
    used: its 5-25 ns segments are shorter than the chain relaxation time (17-95 ns)."""

    out = []
    for f in sorted((ROOT / "results/analysis" / BULK).glob("diffuse_*C/results.json")):
        tr = json.loads(f.read_text())["traj"]
        ok = (
            tr["relaxation"]["ree"]["acf_at_max"] < D47_ACF
            and tr["com_msd"]["msd_rg2_end"] >= D47_MSD_RG2
        )
        if ok:
            t_c = float(f.parent.name.removeprefix("diffuse_").removesuffix("C"))
            out.append((t_c, tr["rg"]["rg_A"]["mean"], tr["rg"]["rg_A"]["sem"]))
    return sorted(out)


def alpha_central(done):
    """alpha_V = -d ln rho / dT at each interior temperature from the 3-point central
    difference of the finished per-temperature densities (1e-4 / K), error from their SEMs
    (as presentation_figures.slopes_central3, without the Birge scaling)."""
    if len(done) < 3:
        return []
    t, r, e = (np.array(v, float) for v in zip(*done))
    ln, le = np.log(r), e / r
    dt = t[2:] - t[:-2]
    a = -(ln[2:] - ln[:-2]) / dt * 1e4
    ae = np.hypot(le[2:], le[:-2]) / dt * 1e4
    return list(zip(t[1:-1], a, ae, strict=True))


def frame_density(fig, k, s, prep, mol):
    t = float(s["t_ns"][k])
    segs = prep["segs"]
    j, sg, live, mean, sem = sweep_now(segs, t, s["raw_t_ns"], s["rho_raw"], s["raw_seg"])
    molecules(
        fig, mol, "viridis", MOB_RANGE[1], MOB_LABEL,
        f"CG PE C240 · 40 chains · bulk      t = {t:.1f} ns", left=0.46,
    )  # fmt: skip
    banner(
        fig,
        f"T = {sg['T_c']:.0f} °C  ({'hold' if sg['kind'] == 'hold' else 'step'})",
        CG,
        x0=0.50,
        width=0.48,
    )
    done, cur = per_temperature(segs, j, sg, live, mean, sem)
    # kappa_T and Rg: the finished segments' values (one per T, the hold where there is one)
    shown = per_temperature(
        [p | {"mean": p["kappa"][0], "sem": p["kappa"][1]} for p in segs], j, sg, live, 0, 0
    )[0]
    # long-hold Rg at a temperature once the sweep has finished it
    t_done = max((p[0] for p in done), default=-1.0)
    rg = [p for p in prep["rg"] if p[0] <= t_done]

    cols, rows = (0.545, 0.785), (0.555, 0.215)  # panel lower-left corners
    w, h = 0.19, 0.27

    def panel(col, row, title, ylabel, ylim):
        ax = fig.add_axes([cols[col], rows[row], w, h])
        ax.set_title(title, pad=10, fontsize=16)
        ax.set_xlim(20, 165)
        ax.set_ylim(*ylim)
        ax.set_ylabel(ylabel, fontsize=14)
        ax.set_xticks([25, 90, 160])
        if row == 1:
            ax.set_xlabel("T (°C)")
        return ax

    value_line(panel(0, 0, "density", "ρ (g/cm³)", (0.75, 0.845)), done, cur)
    value_line(
        panel(1, 0, "thermal expansion coefficient", "α$_V$ (10⁻⁴ K⁻¹)", (4, 10)),
        alpha_central(done),
        None,
    )
    ax_rg = panel(0, 1, "radius of gyration", "R$_g$ (Å)", (28, 34))
    value_line(ax_rg, rg, None)
    ax_rg.text(0.03, 0.04, "300 ns holds, equilibrated only", transform=ax_rg.transAxes,
               fontsize=11, color=GREY)  # fmt: skip
    value_line(panel(1, 1, "isothermal compressibility", "κ$_T$ (GPa⁻¹)", (0.8, 1.8)), shown, None)
    sweep_timeline(fig, segs, t, sg, x0=0.545, width=0.43)


# ---- cooling 500 K -> 25 C (pres_anneal_down) ----


def cool_prepare(s):
    return {}


def frame_cool(fig, k, s, prep, mol):
    """The step cooling: mobility-coloured beads; the density (0.1 ns thermo block means) and
    the mean bead displacement over 1 ns (the colour, averaged) vs time; set-point T below."""
    t = float(s["t_ns"][k])
    tc = float(s["T_set_k"][k]) - 273.15
    molecules(fig, mol, "viridis", MOB_RANGE[1], MOB_LABEL,
              f"CG PE C240 · 40 chains · bulk      t = {t:.1f} ns")  # fmt: skip
    banner(fig, f"T = {tc:.0f} °C", CG)
    t_end = float(s["seg_t_ns"][-1][1])
    d = s["th_t_ns"] <= t
    ax = fig.add_axes([0.58, 0.56, 0.39, 0.27])
    ax.set_title("density", pad=10, fontsize=16)
    ax.plot(s["th_t_ns"][d], s["th_rho"][d], color=CG, lw=2)
    if d.any():
        ax.plot([s["th_t_ns"][d][-1]], [s["th_rho"][d][-1]], "o", color=CG, ms=7)
    ax.set_xlim(0, t_end)
    ax.set_ylim(0.70, 0.86)
    ax.set_ylabel("ρ (g/cm³)")
    ax.tick_params(labelbottom=False)
    m = s["t_ns"] <= t
    ax2 = fig.add_axes([0.58, 0.215, 0.39, 0.27])
    ax2.set_title("mobility (the bead colour, averaged)", pad=10, fontsize=16)
    ax2.plot(s["t_ns"][m], s["mob_mean_A"][m], color=CG, lw=2)
    ax2.plot([t], [s["mob_mean_A"][k]], "o", color=CG, ms=7)
    ax2.set_xlim(0, t_end)
    ax2.set_ylim(0, 25)
    ax2.set_ylabel("mean over 1 ns (Å)")
    ax2.tick_params(labelbottom=False)
    ax_t = fig.add_axes([0.58, 0.055, 0.39, 0.07])
    tb = s["seg_t_ns"].ravel()
    tv = np.repeat(s["seg_T_k"] - 273.15, 2)
    ax_t.plot(tb, tv, color="#c8c8c8", lw=2)
    done = tb <= t
    ax_t.plot(np.append(tb[done], t), np.append(tv[done], tc), color="black", lw=2)
    ax_t.plot([t], [tc], "o", color="black", ms=7)
    ax_t.set_xlim(0, t_end)
    ax_t.set_ylim(0, 230)
    ax_t.set_yticks([25, 200])
    ax_t.tick_params(labelsize=12)
    ax_t.set_ylabel("T (°C)", fontsize=12)
    ax_t.set_xlabel("time (ns)", fontsize=12)


# ---- tensile, crystal vs melt (pres_tensile) ----

TENSILE = {  # system, colour; both 25 C, x, 1e8 /s (render_movies.py pres_tensile_<name>)
    "crystal": ("pe_cg_crystal_7x10x27_s1", "#2f4b7c"),
    "melt": ("pe_cg_amorph_n40_c240_s1", "#c0703a"),
}
TENSILE_VIEW_A = {"crystal": (100.0, 104.0), "melt": (106.0, 104.0)}  # Å shown (x, z)
TENSILE_STEP = 0.0025  # movie strain step; the DCD frames are 0.01 apart


def tensile_series():
    """The x-axis curves and their measured peak / flow stress from analyze tensile's
    results.json, and the movie's strain grid with the DCD frame shown at each step."""
    out = {}
    for name, (system, _) in TENSILE.items():
        res = json.loads(
            (ROOT / "results/analysis" / system / "tensile_25C/results.json").read_text()
        )
        (run,) = res["runs"]
        (a,) = [a for a in run["axes"] if a["axis"] == "x"]
        assert run["rate_per_s"] == 1e8, run["rate_per_s"]
        c = a["curves"]
        out[name] = {
            "e": np.asarray(c["strain"]),
            "raw": np.asarray(c["sigma_true"]),
            "smooth": np.asarray(c["sigma_smooth"]),
            "peak": (a["peak_strain"], a["peak_MPa"]),
            "flow": (a["flow_window"], a["flow_MPa"]),
        }
    strain = np.arange(0, 0.5 + 1e-9, TENSILE_STEP)
    return {"strain": strain, "image": np.rint(strain / 0.01).astype(int), "curves": out}


def frame_tensile(fig, k, s, mols):
    e = float(s["strain"][k])
    # crop each square render (render_movies.py's half_height: 160 Å across) to the box at
    # full strain, then place both at one scale, widths in proportion
    px_per_a = 1080 / (2 * 80.0)
    x0, gap, left = 0.02, 0.015, 0.61  # figure fractions
    scale = (left - gap) / sum(TENSILE_VIEW_A[n][0] for n in TENSILE)  # figure width per Å
    for (name, (_, color)), mol in zip(TENSILE.items(), mols, strict=True):
        wa, ha = TENSILE_VIEW_A[name]
        cx, cy = mol.shape[1] / 2, mol.shape[0] / 2
        hw, hh = wa * px_per_a / 2, ha * px_per_a / 2
        crop = mol[int(cy - hh) : int(cy + hh), int(cx - hw) : int(cx + hw)]
        w, h = wa * scale, ha * scale * W / H
        ax_m = fig.add_axes([x0, 0.5 - h / 2 + 0.03, w, h])
        ax_m.imshow(crop)
        ax_m.set_axis_off()
        fig.text(x0 + w / 2, 0.53 + h / 2 + 0.02, name, ha="center", fontsize=24,
                 fontweight="bold", color=color)  # fmt: skip
        x0 += w + gap
    fig.text(
        0.32, 0.16, f"⟵  strain {100 * e:.0f} %  ⟶", ha="center", fontsize=26, fontweight="bold"
    )
    fig.text(0.03, 0.035, "CG PE C240 · 25 °C · pulled along x at 10⁸ s⁻¹, 1 atm sideways",
             fontsize=20)  # fmt: skip
    ax = fig.add_axes([0.66, 0.17, 0.31, 0.66])
    ax.set_title("tensile stress", pad=14)
    for name, (_, color) in TENSILE.items():
        c = s["curves"][name]
        d = c["e"] <= e
        ax.plot(100 * c["e"][d], c["raw"][d], color=color, lw=0.6, alpha=0.12)
        ax.plot(100 * c["e"][d], c["smooth"][d], color=color, lw=2.8)
        if d.any():
            ax.plot([100 * c["e"][d][-1]], [c["smooth"][d][-1]], "o", color=color, ms=9)
    cr = s["curves"]["crystal"]
    ep, sp = cr["peak"]
    if e >= ep:  # the crystal's tensile strength: the smoothed curve's maximum
        ax.plot([100 * ep], [sp], "*", color=TENSILE["crystal"][1], ms=20, mec="white", zorder=6)
        ax.annotate(f"tensile strength\n{sp:.0f} MPa at {100 * ep:.0f} %", (100 * ep, sp),
                    (100 * ep - 2, sp + 4), ha="right", fontsize=14,
                    color=TENSILE["crystal"][1], fontweight="bold")  # fmt: skip
    me = s["curves"]["melt"]
    (lo, hi), flow = me["flow"]
    if e >= lo:  # the melt's flow stress: the mean stress over the flow window
        ax.axvspan(100 * lo, 100 * min(e, hi), color=TENSILE["melt"][1], alpha=0.08, lw=0)
    if e >= hi - 1e-9:
        ax.plot([100 * lo, 100 * hi], [flow, flow], "--", color=TENSILE["melt"][1], lw=2)
        ax.text(100 * (lo + hi) / 2, flow + 9, f"flow stress {flow:.1f} MPa\n(mean, 30–50 %)",
                ha="center", fontsize=14, color=TENSILE["melt"][1], fontweight="bold")  # fmt: skip
    ax.axhline(0, color=GREY, lw=0.8)
    ax.set_xlim(0, 50)
    ax.set_ylim(-5, 62)
    ax.set_xlabel("strain (%)")
    ax.set_ylabel("σ = −(Pₓₓ − 1 atm)  (MPa)")


def value_tag(ax, text, color, y):
    """A value tag above the plot in ``color``, right-aligned (``tag`` in another colour)."""
    ax.text(1.0, y, text, transform=ax.transAxes, ha="right", va="bottom", fontsize=14,
            color="white", fontweight="bold",
            bbox={"boxstyle": "round,pad=0.35", "fc": color, "ec": "none"})  # fmt: skip


def frame_tensile_alt(fig, k, s, mols, orient=False):
    """The tensile clip in the pres_* layout: strain banner, value tags, no box outlines or raw
    trace; ``orient``: beads coloured by bond alignment with x (render_movies *_b)."""
    e = float(s["strain"][k])
    px_per_a = 1080 / (2 * 80.0)
    x0, gap, left = 0.02, 0.015, 0.58
    scale = (left - gap) / sum(TENSILE_VIEW_A[n][0] for n in TENSILE)
    for (name, (_, color)), mol in zip(TENSILE.items(), mols, strict=True):
        wa, ha = TENSILE_VIEW_A[name]
        cx, cy = mol.shape[1] / 2, mol.shape[0] / 2
        hw, hh = wa * px_per_a / 2, ha * px_per_a / 2
        crop = mol[int(cy - hh) : int(cy + hh), int(cx - hw) : int(cx + hw)]
        w, h = wa * scale, ha * scale * W / H
        ax_m = fig.add_axes([x0, 0.55 - h / 2, w, h])
        ax_m.imshow(crop)
        ax_m.set_axis_off()
        fig.text(x0 + w / 2, 0.57 + h / 2, name, ha="center", fontsize=24, fontweight="bold",
                 color=color)  # fmt: skip
        x0 += w + gap
    fig.text(0.03, 0.035, "CG PE C240 · 25 °C · pulled along x at 10⁸ s⁻¹, 1 atm sideways",
             fontsize=20)  # fmt: skip
    if orient:
        cax = fig.add_axes([0.09, 0.155, 0.42, 0.018])
        cb = fig.colorbar(plt.cm.ScalarMappable(Normalize(-0.5, 1.0), "bwr"), cax=cax,
                          orientation="horizontal", ticks=[-0.5, 0, 0.5, 1])  # fmt: skip
        cb.ax.set_xticklabels(["−0.5\nacross x", "0\nrandom", "0.5", "1\nalong x"])
        cb.ax.tick_params(labelsize=12)
        cb.ax.set_title("bond alignment with the pull axis, P₂(cos θₓ)", fontsize=13)
    banner(fig, f"strain {100 * e:.0f} %", "#333333", x0=0.64, width=0.33)
    ax = fig.add_axes([0.67, 0.2, 0.30, 0.55])
    ax.set_title("tensile stress", pad=14)
    for name, (_, color) in TENSILE.items():
        c = s["curves"][name]
        d = c["e"] <= e
        ax.plot(100 * c["e"][d], c["smooth"][d], color=color, lw=2.8)
        if d.any():
            ax.plot([100 * c["e"][d][-1]], [c["smooth"][d][-1]], "o", color=color, ms=9)
    cr, col_c = s["curves"]["crystal"], TENSILE["crystal"][1]
    early = cr["e"] <= 0.05  # the first peak: the chains start to buckle (frames at 2-6 %)
    i1 = int(np.argmax(np.where(early, cr["smooth"], -np.inf)))
    if e >= cr["e"][i1]:
        ax.annotate(f"chains buckle\n{cr['smooth'][i1]:.0f} MPa at {100 * cr['e'][i1]:.1f} %",
                    (100 * cr["e"][i1], cr["smooth"][i1]),
                    (100 * cr["e"][i1] + 3, cr["smooth"][i1] + 6), fontsize=13, color=col_c,
                    arrowprops={"arrowstyle": "-", "color": col_c, "lw": 1})  # fmt: skip
    ep, sp = cr["peak"]
    if e >= ep:
        ax.plot([100 * ep], [sp], "*", color=col_c, ms=20, mec="white", zorder=6)
        value_tag(ax, f"crystal: strength {sp:.0f} MPa at {100 * ep:.0f} %", col_c, 1.17)
    me, col_m = s["curves"]["melt"], TENSILE["melt"][1]
    (lo, hi), flow = me["flow"]
    if e >= lo:
        ax.axvspan(100 * lo, 100 * min(e, hi), color=col_m, alpha=0.08, lw=0)
    if e >= hi - 1e-9:
        ax.plot([100 * lo, 100 * hi], [flow, flow], "--", color=col_m, lw=2)
        value_tag(ax, f"melt: flow stress {flow:.1f} MPa", col_m, 1.09)
    ax.axhline(0, color=GREY, lw=0.8)
    ax.set_xlim(0, 50)
    ax.set_ylim(-5, 62)
    ax.set_xlabel("strain (%)")
    ax.set_ylabel("σ = −(Pₓₓ − 1 atm)  (MPa)")


# ---- puncture (pres_punct: 25 C vs 160 C) ----

# the wall/region-shaft reruns (D57 amendment)
PUNCT_WALL_JSON = ROOT / "results/analysis/puncture/results.json"
PUNCT_T = (25, 90, 130, 160)  # °C, all on the force plot, rainbow from cold to hot
PUNCT_FILMS = (25, 160)  # the two films shown (render_movies pres_punct_<T>C)
PUNCT_D_MAX = 11.0  # nm, render_movies.py's d_max
PUNCT_SUB = 3  # movie frames per DCD frame (0.2 nm of travel each): the force cursor moves on
PUNCT_CROP = (60, 900, 150, 930)  # rows, columns of the 1080² render kept (220 Å across)


def punct_color(t_c):
    """Rainbow from cold to hot, darkened 20 % so the light greens read on white."""
    r, g, b, _ = plt.cm.rainbow(Normalize(PUNCT_T[0], PUNCT_T[-1])(t_c))
    return (0.8 * r, 0.8 * g, 0.8 * b)


def punct_series():
    """Each run's smoothed force-depth curve and measured peak / break-through from analyze
    puncture's results.json; the movie grid in DCD-frame units of the 25 C film."""
    res = json.loads(PUNCT_WALL_JSON.read_text())
    out = {}
    for t_c in PUNCT_T:
        tail = f"pe_cg_film_{t_c}C_n640_c240_s1_rep441/puncture_{t_c}C_v1_R2nm_w1"
        (run,) = [r for r in res["runs"] if r["run_dir"].endswith(tail)]
        assert run["v_m_s"] == 1.0 and run["r_nm"] == 2.0, (run["v_m_s"], run["r_nm"])
        fr = [f for f in run["frames"] if f["d_nm"] <= PUNCT_D_MAX]
        c = run["curve"]["curves"]
        out[t_c] = {
            "d_frames": np.array([f["d_nm"] for f in fr]),
            "depth": np.array(c["depth_nm"]),
            "force": np.array(c["force_smooth_nN"], float),
            "peak": (run["summary"]["d_peak_nm"], run["summary"]["f_peak_nN"]),
            "d_break": run["summary"]["d_break_nm"],
            "thickness": run["thickness_nm"],
        }
    n = min(len(out[t]["d_frames"]) for t in PUNCT_FILMS)
    u = np.arange(0, n - 1 + 1e-9, 1 / PUNCT_SUB)
    return {"u": u, "image": np.rint(u).astype(int), "runs": out}


def frame_punct(fig, k, s, mols):
    u = float(s["u"][k])
    r0, r1, c0, c1 = PUNCT_CROP
    x0, gap, w = 0.02, 0.02, 0.29  # figure fractions; two renders side by side
    h = w * (r1 - r0) / (c1 - c0) * W / H
    depth = {
        t: float(np.interp(u, np.arange(len(r["d_frames"])), r["d_frames"]))
        for t, r in s["runs"].items()
    }
    for t_c, mol in zip(PUNCT_FILMS, mols, strict=True):
        ax_m = fig.add_axes([x0, 0.52 - h / 2, w, h])
        ax_m.imshow(mol[r0:r1, c0:c1])
        ax_m.set_axis_off()
        fig.text(x0 + w / 2, 0.54 + h / 2, f"{t_c} °C", ha="center", fontsize=24,
                 fontweight="bold", color=punct_color(t_c))  # fmt: skip
        x0 += w + gap
    fig.text(0.03, 0.035, "CG PE C240 film, 640 chains, 6.5–6.7 nm thick · 2 nm radius tip at 1 m/s · "
             "2.5 nm slice through the axis", fontsize=18)  # fmt: skip
    banner(fig, f"tip depth {depth[PUNCT_FILMS[0]]:.1f} nm", "#333333", x0=0.64, width=0.33)
    ax = fig.add_axes([0.67, 0.2, 0.30, 0.6])
    ax.set_title("force on the tip", pad=14)
    th = np.mean([r["thickness"] for r in s["runs"].values()])
    ax.axvspan(0, th, color=GREY, alpha=0.08, lw=0)
    ax.text(th / 2, 0.02, "inside the film\n(t = 0 thickness)", ha="center", va="bottom",
            transform=ax.get_xaxis_transform(), fontsize=12, color=GREY)  # fmt: skip
    for row, (t_c, r) in enumerate(s["runs"].items()):
        color, d = punct_color(t_c), depth[t_c]
        m = r["depth"] <= d
        ax.plot(r["depth"][m], r["force"][m], color=color, lw=2.6)
        if m.any():
            ax.plot([r["depth"][m][-1]], [r["force"][m][-1]], "o", color=color, ms=8)
        dp, fp = r["peak"]
        text = f"{t_c} °C"
        if d >= dp:  # the maximum of the smoothed force
            ax.plot([dp], [fp], "*", color=color, ms=18, mec="white", zorder=6)
            text += f"   peak {fp:.2f} nN"
        if d >= r["d_break"]:  # force has dropped and the path ahead of the tip is clear
            ax.axvline(r["d_break"], color=color, ls=":", lw=1.8)
            text += f",  through at {r['d_break']:.1f} nm"
        ax.text(0.99, 0.97 - 0.065 * row, text, ha="right", va="top", transform=ax.transAxes,
                fontsize=13, color=color, fontweight="bold",
                bbox={"fc": "white", "ec": "none", "pad": 1}, zorder=7)  # fmt: skip
    ax.axhline(0, color=GREY, lw=0.8)
    ax.set_xlim(-2, PUNCT_D_MAX)
    ax.set_ylim(-0.1, 0.95)
    ax.set_xlabel("tip depth below the film top (nm)")
    ax.set_ylabel("F (nN)")


CLIPS = {
    # stills of a restyled pres_tensile (--stills only for now)
    "pres_tensile_alt_a": {
        "sources": ["pres_tensile_crystal_a", "pres_tensile_melt_a"],
        "series": tensile_series,
        "frame": frame_tensile_alt,
    },
    "pres_tensile_alt_b": {
        "sources": ["pres_tensile_crystal_b", "pres_tensile_melt_b"],
        "series": tensile_series,
        "frame": lambda fig, k, s, mols: frame_tensile_alt(fig, k, s, mols, orient=True),
    },
    "pres_punct": {
        "sources": ["pres_punct_25C", "pres_punct_160C"],
        "series": punct_series,
        "frame": frame_punct,
    },
    "pres_melt_500K": {"prepare": d47_prepare, "frame": frame_d47},
    "pres_pore_gamma": {"prepare": gamma_prepare, "frame": frame_gamma},
    "pres_anneal_up": {"prepare": density_prepare, "frame": frame_density},
    "pres_anneal_down": {"prepare": cool_prepare, "frame": frame_cool},
    # composed from two bare renders; data from results.json, no series.npz
    "pres_tensile": {
        "sources": ["pres_tensile_crystal", "pres_tensile_melt"],
        "series": tensile_series,
        "frame": frame_tensile,
    },
}


OVITO_PY = Path.home() / "projects/installations/ovito-viewer/bin/python"


def encode(frames_dir: Path, name: str, dst: Path, fps: int):
    """MP4 of the frames: ffmpeg if installed, else OVITO's encoder (render_movies.py's
    encode_mp4, in the OVITO environment); and a GIF at half size (shrink_gif.py)."""
    frames = sorted(frames_dir.glob(f"{name}_*.png"))
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        subprocess.run(
            [ffmpeg, "-y", "-loglevel", "error", "-framerate", str(fps), "-i",
             str(frames_dir / f"{name}_%04d.png"), "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-crf", "18", str(dst)],
            check=True,
        )  # fmt: skip
    elif OVITO_PY.exists():  # its python runs script files only (no -c)
        import tempfile

        code = (
            "import sys\nfrom pathlib import Path\n"
            f"sys.path.insert(0, {str(ROOT / 'scripts')!r})\n"
            "from render_snapshots import ensure_vulkan\nensure_vulkan(2)\n"
            "from render_movies import encode_mp4\n"
            f"encode_mp4([Path(p) for p in {[str(f) for f in frames]!r}], Path({str(dst)!r}),"
            f" {fps}, ({W}, {H}))\n"
        )
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as fh:
            fh.write(code)
        try:
            subprocess.run([str(OVITO_PY), fh.name], check=True)
        finally:
            Path(fh.name).unlink()
    else:
        print("no ffmpeg or OVITO: no MP4")
    if dst.exists():
        print(dst)
    from shrink_gif import main as shrink

    gif = dst.with_suffix(".gif")
    shrink([str(frames_dir), str(gif), "--width", "960", "--colors", "128", "--fps", str(fps),
            "--hold-last", "2"])  # fmt: skip
    print(gif, f"({len(frames)} frames)")


def compose_sources(args, clip, out_root, base):
    """A clip composed from other clips' bare renders (one per source, same DCD frames)."""
    s = clip["series"]()
    sub = "bare_stills" if args.stills else "bare"
    bare = [sorted((out_root / c / sub).glob("*.png")) for c in clip["sources"]]
    n, last = len(s["image"]), int(s["image"][-1])
    if args.stills:  # render_movies --stills: first, middle and last DCD frame
        picks = [(0, 0), (int(np.searchsorted(s["image"], last // 2)), 1), (n - 1, 2)]
    else:
        if {len(b) for b in bare} != {last + 1}:
            raise SystemExit(f"{[len(b) for b in bare]} bare renders, {last + 1} wanted")
        picks = [(k, int(s["image"][k])) for k in range(n)]
    out = base / ("panels_stills" if args.stills else "panels")
    out.mkdir(parents=True, exist_ok=True)
    cache = {}
    for j, (k, img) in enumerate(picks):
        if img not in cache:
            cache = {img: [plt.imread(b[img]) for b in bare]}
        fig = plt.figure(figsize=(W / DPI, H / DPI), dpi=DPI, facecolor="white")
        clip["frame"](fig, k, s, cache[img])
        dst = out / f"{args.clip}_{j:04d}.png"
        fig.savefig(dst, dpi=DPI, facecolor="white")
        plt.close(fig)
        print(dst, flush=True)
    if not args.stills:
        encode(out, args.clip, base / f"{args.clip}_panels.mp4", args.fps)
    return 0


def main(argv=None) -> int:
    args = parse_args(argv)
    out_root = args.out or ROOT / "results" / "presentation" / "renders" / "movies"
    base = out_root / args.clip
    clip = CLIPS[args.clip]
    if "sources" in clip:
        return compose_sources(args, clip, out_root, base)
    s = dict(np.load(base / "data" / "series.npz"))
    bare = sorted((base / ("bare_stills" if args.stills else "bare")).glob("*.png"))
    if not bare:
        raise SystemExit(f"{base}: no bare renders (render_movies.py {args.clip} --bare)")
    n = len(s["t_ns"])
    if args.stills:  # render_movies --stills: first, middle and last frame
        picks = [0, (n - 1) // 2, n - 1]
    else:
        if len(bare) != n:
            raise SystemExit(f"{len(bare)} bare renders for {n} frames in series.npz")
        picks = list(range(n))
    prep = clip["prepare"](s)
    out = base / ("panels_stills" if args.stills else "panels")
    out.mkdir(parents=True, exist_ok=True)
    for j, (k, path) in enumerate(zip(picks, bare, strict=True)):
        fig = plt.figure(figsize=(W / DPI, H / DPI), dpi=DPI, facecolor="white")
        clip["frame"](fig, k, s, prep, plt.imread(path))
        dst = out / f"{args.clip}_{j:04d}.png"
        fig.savefig(dst, dpi=DPI, facecolor="white")
        plt.close(fig)
        print(dst, flush=True)
    if not args.stills:
        encode(out, args.clip, base / f"{args.clip}_panels.mp4", args.fps)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
