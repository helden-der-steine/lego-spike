"""Build a 16:9 presentation-ready PDF summarizing preprocessed policy & main-run analyses.

Run from the repository root with::

    uv run python -m host.build_slides_pdf
"""

from __future__ import annotations

import argparse
import csv
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np
from PIL import Image


ROOT = Path.cwd()
GRAPHS_DIR = ROOT / "graphs"
ANALYSIS_DIR = ROOT / "analysis"
DEFAULT_PDF = ANALYSIS_DIR / "policy_comparison_slides.pdf"
SLIDE_SIZE = (13.333, 7.5)
TEAL = "#009682"
DARK = "#111827"
MUTED = "#475569"
BORDER = "#CBD5E1"
FOOTER_DATE = "December 16, 2026"


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _new_slide(title: str, slide_num: int, total_slides: int) -> plt.Figure:
    """Create a 16:9 slide canvas with consistent header and footer."""
    fig = plt.figure(figsize=SLIDE_SIZE, facecolor="white")
    fig.text(0.04, 0.925, title, fontsize=22, fontweight="bold", color=DARK, va="top")

    # Top subtle accent bar + bottom footer line
    line_top = plt.Line2D([0.04, 0.96], [0.875, 0.875], color=TEAL, linewidth=1.8, transform=fig.transFigure)
    line_bot = plt.Line2D([0.04, 0.96], [0.065, 0.065], color=BORDER, linewidth=0.9, transform=fig.transFigure)
    fig.add_artist(line_top)
    fig.add_artist(line_bot)

    fig.text(0.04, 0.032, f"{slide_num} / {total_slides}", fontsize=9.5, fontweight="bold", color=DARK)
    fig.text(0.11, 0.032, FOOTER_DATE, fontsize=9.5, color=MUTED)
    fig.text(
        0.96,
        0.032,
        "LEGO SPIKE Prime SIR Simulation · Preprocessed Policy Evaluation",
        fontsize=9.5,
        color=MUTED,
        ha="right",
    )
    return fig


def _draw_bullets(
    fig: plt.Figure,
    bullets: list[tuple[str, str]],
    *,
    x: float,
    y_top: float,
    wrap_chars: int,
    fontsize: float = 11.2,
    step_gap: float = 0.022,
    line_h: float = 0.028,
) -> None:
    """Render wrapped bullets with teal square markers and bold lead-ins."""
    y = y_top
    for lead, body in bullets:
        fig.text(x, y, "▪", fontsize=fontsize + 2, color=TEAL, va="top", fontweight="bold")
        full = f"{lead} — {body}"
        wrapped = textwrap.wrap(full, width=wrap_chars)
        for line_idx, line in enumerate(wrapped):
            if line_idx == 0 and " — " in line:
                lead_part, rest = line.split(" — ", 1)
                # Render bold lead-in followed by regular body on first line
                t_obj = fig.text(x + 0.018, y, f"{lead_part} — ", fontsize=fontsize, fontweight="bold", color=DARK, va="top")
                fig.canvas.draw()
                bbox = t_obj.get_window_extent(fig.canvas.get_renderer()).transformed(fig.transFigure.inverted())
                fig.text(bbox.x1, y, rest, fontsize=fontsize, color=DARK, va="top")
            elif line_idx == 0:
                fig.text(x + 0.018, y, line, fontsize=fontsize, fontweight="bold", color=DARK, va="top")
            else:
                fig.text(x + 0.018, y, line, fontsize=fontsize, color=DARK, va="top")
            y -= line_h
        y -= step_gap


def _embed_image(fig: plt.Figure, img_path: Path, box: tuple[float, float, float, float]) -> None:
    """Place a PNG inside `box = (left, bottom, width, height)` preserving aspect ratio."""
    with Image.open(img_path) as im:
        w_px, h_px = im.size
        arr = np.asarray(im)
    left, bottom, width, height = box
    fig_w, fig_h = SLIDE_SIZE
    box_aspect = (width * fig_w) / (height * fig_h)
    img_aspect = w_px / h_px
    if img_aspect > box_aspect:
        new_h = height * (box_aspect / img_aspect)
        bottom = bottom + (height - new_h) / 2.0
        height = new_h
    else:
        new_w = width * (img_aspect / box_aspect)
        left = left + (width - new_w) / 2.0
        width = new_w
    ax = fig.add_axes([left, bottom, width, height])
    ax.imshow(arr)
    ax.axis("off")


def _slide_overview(pdf: PdfPages, slide_num: int, total: int, preview_dir: Path | None) -> None:
    fig = _new_slide("Policy Evaluation · Scope, Selection & Headline Results", slide_num, total)

    ax_tbl = fig.add_axes([0.04, 0.50, 0.92, 0.34])
    ax_tbl.axis("off")
    headers = [
        "Policy Scenario",
        "Good Complete\nRuns",
        "Showcase\nSelected",
        "Mean Ever I\n(Top-5 / All)",
        "Mean Peak I\n(Top-5)",
        "Mean End\n(min)",
        "Mean I Lifetime\n(s)",
        "Post-30s β̂\n(/s)",
        "Key Policy Outcome\n(Top-5 Mean)",
    ]
    rows = [
        ["Default SIR (No Policy)", "6", "5", "7.4 / 7.7", "4.8", "6.3", "120.0", "0.0552", "0 D, 0 V (long tail)"],
        ["Vaccination (SIRV)", "5", "5", "6.2 / 6.2", "5.4", "4.6", "120.0", "0.0712", "3.0 vaccinated (all Green)"],
        ["Deadly Illness (SIRD)", "8", "5", "6.2 / 5.1", "4.2", "4.8", "111.6", "0.0557", "1.00 deaths (0.75 across 8)"],
        ["Lockdown & Re-infection", "0", "0", "—", "—", "—", "—", "—", "No recorded logs yet"],
    ]
    tbl = ax_tbl.table(
        cellText=rows,
        colLabels=headers,
        loc="center",
        cellLoc="center",
        colWidths=[0.18, 0.08, 0.07, 0.11, 0.08, 0.08, 0.11, 0.09, 0.20],
    )
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(9.6)
    tbl.scale(1.0, 2.3)
    for (r_i, _c_i), cell in tbl.get_celld().items():
        cell.set_edgecolor(BORDER)
        if r_i == 0:
            cell.set_facecolor(TEAL)
            cell.set_text_props(color="white", fontweight="bold")
        elif r_i == 4:
            cell.set_facecolor("#F1F5F9")
            cell.set_text_props(color=MUTED)
        elif r_i % 2 == 0:
            cell.set_facecolor("#F8FAFC")

    _draw_bullets(
        fig,
        [
            (
                "Strict good-complete filter",
                "Only 10-robot runs with 1 initial seed, ≥1 secondary infection, I = 0 at end, active navigation (≥15 zone changes), and no early robot dropout (≤20 s) are included.",
            ),
            (
                "5 best runs per active group",
                "Selected across distinct cumulative case levels after telemetry preprocessing so each 5-run showcase spans small, medium, and saturated outbreaks with zero missed transitions.",
            ),
            (
                "Core contrast vs. Main (No Policy)",
                "Vaccination cut ever-infected cases (-16% on top-5, -27% duration) and eliminated Green-zone infections (0%); Deadly Illness trimmed cases via early immobilization at the cost of 0.75–1.00 deaths/run.",
            ),
        ],
        x=0.04,
        y_top=0.43,
        wrap_chars=112,
        fontsize=11.5,
        step_gap=0.025,
    )
    _save_slide(fig, pdf, slide_num, preview_dir)


def _slide_preprocessing(
    pdf: PdfPages, prep_rows: list[dict[str, str]], slide_num: int, total: int, preview_dir: Path | None
) -> None:
    fig = _new_slide("Data Quality · Raw Telemetry Audit & Preprocessing", slide_num, total)

    totals = {
        "Start offset\n(+0.2 s shifted)": len(prep_rows),
        "Seam flickers\n(<1.5 s collapsed)": sum(int(r["collapsed_seam_flicker"]) for r in prep_rows),
        "Round-trip\nzones dropped": sum(int(r["dropped_roundtrip_zone"]) for r in prep_rows),
        "Dropped Recovery\nreconstructed": sum(int(r["reconstructed_recovery"]) for r in prep_rows),
        "Silent zone\nchanges inferred": sum(int(r["inferred_silent_zone"]) for r in prep_rows),
        "Invalid '0'\nzones backfilled": sum(int(r["fixed_invalid_zone"]) for r in prep_rows),
    }

    ax = fig.add_axes([0.06, 0.16, 0.48, 0.64])
    labels = list(totals.keys())
    vals = list(totals.values())
    colors = [TEAL, "#2563EB", "#3B82F6", "#7C3AED", "#F59E0B", "#DC2626"]
    bars = ax.barh(range(len(labels)), vals, color=colors, alpha=0.88, edgecolor=DARK, linewidth=0.7)
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels, fontsize=9.8)
    ax.invert_yaxis()
    ax.set_xlabel("Count across 19 good complete runs", fontsize=10)
    ax.set_title("Repairs Applied by Telemetry Preprocessing", fontsize=12, fontweight="bold")
    ax.set_xlim(0, max(vals) * 1.25)
    ax.grid(axis="x", linestyle=":", alpha=0.45)
    for bar, v in zip(bars, vals):
        ax.text(v + 0.4, bar.get_y() + bar.get_height() / 2, str(v), va="center", fontweight="bold", fontsize=10)

    _draw_bullets(
        fig,
        [
            ("Start alignment", "Shifted all 19 runs by -0.2 s BLE start offset so every trajectory begins cleanly at t = 0.0 s."),
            ("Seam-flicker cleanup", "Collapsed 22 transient <1.5 s mat-border blips + 3 round-trips that inflated mobility and split exposure timers."),
            ("Border & dropped packets", "Backfilled 2 '0' border zones (run_14) and reconstructed 3 missed Recovery (120 s) + 2 silent zone packets -> 0 inferred transitions."),
            ("Bad-file exclusions", "Removed 1 MD5 duplicate (run_03_20261123), 10 post-STOP bleed fragments, 2 robot dropouts (Held-8 @ 14.8 s, Held-3 @ 164.9 s), and 4 active-I runs."),
        ],
        x=0.57,
        y_top=0.80,
        wrap_chars=48,
        fontsize=11.0,
        step_gap=0.025,
    )
    _save_slide(fig, pdf, slide_num, preview_dir)


def _slide_wide_top_bullets(
    pdf: PdfPages,
    title: str,
    img_path: Path,
    bullets: list[tuple[str, str]],
    slide_num: int,
    total: int,
    preview_dir: Path | None,
) -> None:
    fig = _new_slide(title, slide_num, total)
    _embed_image(fig, img_path, (0.04, 0.34, 0.92, 0.51))
    _draw_bullets(
        fig,
        bullets,
        x=0.04,
        y_top=0.31,
        wrap_chars=116,
        fontsize=10.7,
        step_gap=0.015,
        line_h=0.024,
    )
    _save_slide(fig, pdf, slide_num, preview_dir)


def _slide_left_graph_right_bullets(
    pdf: PdfPages,
    title: str,
    img_path: Path,
    bullets: list[tuple[str, str]],
    slide_num: int,
    total: int,
    preview_dir: Path | None,
) -> None:
    fig = _new_slide(title, slide_num, total)
    _embed_image(fig, img_path, (0.035, 0.11, 0.575, 0.73))
    _draw_bullets(
        fig,
        bullets,
        x=0.63,
        y_top=0.81,
        wrap_chars=42,
        fontsize=11.0,
        step_gap=0.026,
        line_h=0.027,
    )
    _save_slide(fig, pdf, slide_num, preview_dir)


def _save_slide(fig: plt.Figure, pdf: PdfPages, slide_num: int, preview_dir: Path | None) -> None:
    pdf.savefig(fig, dpi=200)
    if preview_dir is not None:
        preview_dir.mkdir(parents=True, exist_ok=True)
        fig.savefig(preview_dir / f"slide_{slide_num:02d}.png", dpi=150)
    plt.close(fig)


def build_pdf(out_pdf: Path = DEFAULT_PDF, preview_dir: Path | None = None) -> Path:
    """Assemble the 10-slide presentation PDF from generated graphs and CSVs."""
    prep_rows = _read_csv(ANALYSIS_DIR / "preprocessing_summary.csv")
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    total = 10

    with PdfPages(out_pdf) as pdf:
        _slide_overview(pdf, 1, total, preview_dir)
        _slide_preprocessing(pdf, prep_rows, 2, total, preview_dir)

        _slide_wide_top_bullets(
            pdf,
            "Main Run (Default SIR, No Policy) · 5 Best Complete Runs",
            GRAPHS_DIR / "default" / "epidemic_curves_5_runs.png",
            [
                ("High saturation & long tail", "Selected runs (6/10 to 9/10 infected) averaged 7.4/10 cases (7.7/10 across all 6 good runs), mean peak 4.8, clearing at 6.3 min (up to 8.1 min)."),
                ("Baseline transmission anchor", "Exact 120.0 s infectious period, empirical post-30 s hazard β̂ = 0.0552 /s (config 0.0500 /s), Patient 0 sparked 1.50 cases vs. 0.75 later."),
            ],
            3,
            total,
            preview_dir,
        )
        _slide_wide_top_bullets(
            pdf,
            "Main Run (Default SIR, No Policy) · Spatial Risk & Compartment Envelope",
            GRAPHS_DIR / "default" / "zone_analysis.png",
            [
                ("Well-mixed arena, Red/Blue hotspots", "Robots dwelled ~25% per zone; Red (12.8 / 100 r-min, n=10) and Blue (10.8 / 100 r-min, n=14) led over Yellow (7.4) and Green (9.0)."),
                ("Strict 30 s contact gate & types", "0/82 episodes <30 s caused infection; 32/55 (58%) ≥30 s converted. Type A (80%) and Type B (67%) both averaged 172 s to infection."),
            ],
            4,
            total,
            preview_dir,
        )
        _slide_wide_top_bullets(
            pdf,
            "Policy 1 · Vaccination (SIRV) · 5 Complete Runs",
            GRAPHS_DIR / "vaccination" / "epidemic_curves_5_runs.png",
            [
                ("Cuts cases & clips the late tail", "Mean ever-infected dropped from 7.4 → 6.2/10 and outbreak end fell from 6.3 → 4.6 min (-27%) once 3.0 robots/run entered V after 60 s."),
                ("Early peak still reaches 5.4", "Because vaccination opens at 1.0 min, Patient 0 still sparked 2.20 early cases; later-generation spread dropped to 0.58 cases/robot."),
            ],
            5,
            total,
            preview_dir,
        )
        _slide_wide_top_bullets(
            pdf,
            "Policy 1 · Vaccination (SIRV) · Green-Zone Shield Mechanism",
            GRAPHS_DIR / "vaccination" / "zone_analysis.png",
            [
                ("Green dropped to 0 infections", "Robots still spent 22% of dwell time (51.3 r-min) in Green, but 15 Green-zone vaccinations collapsed S-with-I exposure to 1.2 r-min -> 0.0 / 100 r-min."),
                ("Risk shifted to Yellow & Blue", "Yellow (22.6 / 100 r-min, n=15, S-I=20.3 m) and Blue (16.9 / 100 r-min, n=10) drove 96% of remaining infections; β̂ remained 0.0712 /s."),
            ],
            6,
            total,
            preview_dir,
        )
        _slide_wide_top_bullets(
            pdf,
            "Policy 2 · Deadly Illness (SIRD) · 5 Best Complete Runs",
            GRAPHS_DIR / "deadly_illness" / "epidemic_curves_5_runs.png",
            [
                ("Bimodal outbreaks & lower peak", "Showcase mean 6.2/10 (5.1/10 across all 8 good runs) and peak 4.2: early deaths choked 3 runs at 3–5/10, while surviving spreaders reached 9–10/10."),
                ("Mortality cost", "Averaged 1.00 death/run in the showcase (0.75 across all 8 good runs) — lower case counts reflect robot immobilization, not safe prevention."),
            ],
            7,
            total,
            preview_dir,
        )
        _slide_wide_top_bullets(
            pdf,
            "Policy 2 · Deadly Illness (SIRD) · Exposure & Infectious Lifetime",
            GRAPHS_DIR / "deadly_illness" / "exposure_analysis.png",
            [
                ("30 s gate intact, β̂ unchanged", "0/31 episodes <30 s caused infection; 26/33 (79%) ≥30 s converted with β̂ = 0.0557 /s — matching Default's per-second transmission rate."),
                ("Truncated infectious window", "Five deaths (47–90 s into I) cut mean infectious lifetime from 120.0 → 111.6 s, halving later-generation secondary cases from 0.75 → 0.50."),
            ],
            8,
            total,
            preview_dir,
        )
        _slide_wide_top_bullets(
            pdf,
            "Cross-Policy Comparison · Epidemic Curves & Outcomes",
            GRAPHS_DIR / "policy_comparison" / "selected_epidemic_curves.png",
            [
                ("Three distinct curve shapes", "Default sustains a broad 6.3 min plateau; Vaccination peaks early at 1.8–2.5 min then collapses cleanly by 4.6 min; Deadly Illness stays low on average (4.2 peak) with high variance."),
                ("Complete outcomes overview", "See graphs/policy_comparison/selected_outcomes.png for per-run medians across Ever Infected, Peak I, Outbreak End, Deaths, and Vaccinated."),
            ],
            9,
            total,
            preview_dir,
        )
        _slide_left_graph_right_bullets(
            pdf,
            "Cross-Policy Impact · Why Policies Changed Outcomes",
            GRAPHS_DIR / "policy_comparison" / "policy_impact_summary.png",
            [
                ("Constant β̂, different mechanisms", "Post-30 s β̂ stayed near 0.05–0.07 /s across all runs; policies acted by removing S (V) or truncating I (D)."),
                ("Green-zone protection works", "Vaccinating 3.0 robots/run cut Green S-I exposure to 1.2 m (0 infections) and shortened outbreaks by 27%."),
                ("Mortality is a blunt brake", "SIRD halved downstream reproduction (0.50) via 47–90 s deaths, yet Patient 0 still sparked 2.60 cases during the 45 s grace window."),
                ("Next experiments needed", "Record 5+ complete runs for Lockdown and Re-infection to add them to this benchmark."),
            ],
            10,
            total,
            preview_dir,
        )

    print(f"PDF slide deck saved -> {out_pdf}")
    return out_pdf


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a 16:9 slide-deck PDF from policy visuals.")
    parser.add_argument("--out", type=Path, default=DEFAULT_PDF, help="Output PDF path.")
    parser.add_argument("--preview-dir", type=Path, default=None, help="Optional PNG preview directory.")
    args = parser.parse_args(argv)
    build_pdf(args.out, args.preview_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
