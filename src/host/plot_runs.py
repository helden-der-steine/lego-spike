"""Generate epidemic and spatial graphs from LEGO SPIKE SIR simulation logs.

Usage examples:
    uv run python -m host.plot_runs
    uv run python -m host.plot_runs logs/run_01_20261130_144726.json
    uv run python -m host.plot_runs logs/run_01_*.json --compare
    uv run python -m host.plot_runs --all --split
"""

from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.patches as mpatches
import matplotlib.pyplot as plt

try:
    from shared.enums import Scenario
    from shared.sim_config import (
        ACTIVE_SCENARIO,
        LOCKDOWN_START_MS,
        VACCINATION_START_MS,
        VACCINATION_ZONE,
    )

    CONFIG_SCENARIO: str = str(ACTIVE_SCENARIO)
    CONFIG_LOCKDOWN_START_S: float | None = LOCKDOWN_START_MS / 1000.0
    CONFIG_VAX_START_S: float | None = VACCINATION_START_MS / 1000.0
    CONFIG_VAX_ZONE: str = str(VACCINATION_ZONE)
    SCENARIO_CHOICES: tuple[str, ...] = tuple(str(s) for s in Scenario)
except Exception:
    CONFIG_SCENARIO = "default"
    CONFIG_LOCKDOWN_START_S = None
    CONFIG_VAX_START_S = None
    CONFIG_VAX_ZONE = ""
    SCENARIO_CHOICES = ("default", "deadly_illness", "lockdown", "re_infection", "vaccination")

VALID_SIR_STATES = ("S", "I", "R", "V", "D")
STANDARD_ZONES = ("Red", "Yellow", "Green", "Blue")

SIR_COLORS = {
    "S": "#2563EB",  # blue
    "I": "#DC2626",  # red
    "R": "#16A34A",  # green
    "V": "#7C3AED",  # purple
    "D": "#475569",  # slate gray (deceased)
}

ZONE_COLORS = {
    "Red": "#EF4444",
    "Yellow": "#EAB308",
    "Green": "#22C55E",
    "Blue": "#3B82F6",
    "White": "#94A3B8",
    "0": "#64748B",
}


@dataclass
class RobotSummary:
    robot_id: int
    agent_type: str = "?"
    vaccinated: str = "No"
    start_state: str = "S"
    end_state: str = "S"
    start_zone: str = "?"
    end_zone: str = "?"
    first_t: float = 0.0
    last_t: float = 0.0
    sample_count: int = 0
    zone_changes: int = 0
    infection_t: float | None = None
    infection_zone: str | None = None
    recovery_t: float | None = None
    recovery_zone: str | None = None
    inferred_recovery_t: float | None = None
    death_t: float | None = None
    death_zone: str | None = None
    inferred_death_t: float | None = None
    vaccination_t: float | None = None
    vaccination_zone: str | None = None
    inferred_vaccination_t: float | None = None
    infection_times: list[float] = field(default_factory=list)
    recovery_times: list[float] = field(default_factory=list)
    exposure_s: float = 0.0
    zone_dwell_s: dict[str, float] = field(default_factory=dict)
    state_segments: list[tuple[float, float, str]] = field(default_factory=list)
    zone_events: list[tuple[float, str]] = field(default_factory=list)
    sample_gaps: list[tuple[float, float, float]] = field(default_factory=list)


@dataclass
class RunAnalysis:
    path: Path
    entries: list[dict[str, Any]]
    start_t: float
    end_t: float
    duration_s: float
    robot_ids: list[int]
    sir_timeline: list[tuple[float, int, int, int, int, int]]  # (t, S, I, R, V, D)
    peak_infected: int
    peak_start_t: float
    peak_end_t: float
    outbreak_end_t: float | None
    infections_by_zone: Counter[str]
    deaths_by_zone: Counter[str]
    vaccinations_by_zone: Counter[str]
    zone_dwell_s: dict[str, float]
    robots: dict[int, RobotSummary]
    infection_events: list[dict[str, Any]]
    recovery_events: list[dict[str, Any]]
    death_events: list[dict[str, Any]]
    vaccination_events: list[dict[str, Any]]
    inferred_transitions: list[tuple[float, int, str, str, str]]


def load_run_entries(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)
    if not isinstance(raw, list):
        raise ValueError(f"Expected JSON list in {path}")
    entries = [
        row
        for row in raw
        if isinstance(row, dict)
        and row.get("SIR_State") in VALID_SIR_STATES
        and isinstance(row.get("ID"), int)
        and isinstance(row.get("Time_Stamp"), (int, float))
    ]
    entries.sort(key=lambda r: (float(r["Time_Stamp"]), int(r["ID"])))
    return entries


def analyze_run(path: Path) -> RunAnalysis:
    entries = load_run_entries(path)
    if not entries:
        raise ValueError(f"No valid robot telemetry entries found in {path}")

    start_t = float(entries[0]["Time_Stamp"])
    end_t = float(entries[-1]["Time_Stamp"])
    by_id: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in entries:
        by_id[int(row["ID"])].append(row)

    robot_ids = sorted(by_id)
    robots: dict[int, RobotSummary] = {}
    inferred_transitions: list[tuple[float, int, str, str, str]] = []

    for rid in robot_ids:
        evs = by_id[rid]
        first = evs[0]
        last = evs[-1]
        samples = [e for e in evs if e.get("Event") == "Sample"]
        sample_ts = [float(e["Time_Stamp"]) for e in samples]
        gaps = [
            (sample_ts[i], sample_ts[i + 1], round(sample_ts[i + 1] - sample_ts[i], 1))
            for i in range(len(sample_ts) - 1)
            if sample_ts[i + 1] - sample_ts[i] > 6.5
        ]

        rs = RobotSummary(
            robot_id=rid,
            agent_type=str(first.get("Agent_Type", "?")),
            vaccinated="Yes"
            if any(str(e.get("Vaccinated", "No")) == "Yes" or str(e.get("SIR_State")) == "V" for e in evs)
            else "No",
            start_state=str(first["SIR_State"]),
            end_state=str(last["SIR_State"]),
            start_zone=str(first.get("Zone", "?")),
            end_zone=str(last.get("Zone", "?")),
            first_t=float(first["Time_Stamp"]),
            last_t=float(last["Time_Stamp"]),
            sample_count=len(samples),
            zone_changes=sum(1 for e in evs if e.get("Event") == "change_zone"),
            sample_gaps=gaps,
        )

        seg_start_t = rs.first_t
        curr_state = rs.start_state
        rs.zone_events.append((rs.first_t, rs.start_zone))

        for ev in evs:
            t = float(ev["Time_Stamp"])
            ev_name = str(ev.get("Event", ""))
            st = str(ev["SIR_State"])
            zn = str(ev.get("Zone", "?"))

            if ev_name == "change_zone":
                rs.zone_events.append((t, zn))
            elif ev_name == "Infection":
                rs.infection_t = t
                rs.infection_zone = zn
                rs.infection_times.append(t)
            elif ev_name == "Recovery":
                rs.recovery_t = t
                rs.recovery_zone = zn
                rs.recovery_times.append(t)
            elif ev_name == "Death":
                rs.death_t = t
                rs.death_zone = zn
            elif ev_name == "Vaccination":
                rs.vaccination_t = t
                rs.vaccination_zone = zn

            if st != curr_state:
                rs.state_segments.append((seg_start_t, t, curr_state))
                if ev_name not in ("Infection", "Recovery", "Death", "Vaccination"):
                    inferred_transitions.append((t, rid, f"{curr_state}->{st}", ev_name, zn))
                    if curr_state == "I" and st == "R" and rs.recovery_t is None:
                        rs.inferred_recovery_t = t
                    elif curr_state == "I" and st == "D" and rs.death_t is None:
                        rs.inferred_death_t = t
                    elif st == "V" and rs.vaccination_t is None:
                        rs.inferred_vaccination_t = t
                seg_start_t = t
                curr_state = st

        rs.state_segments.append((seg_start_t, rs.last_t, curr_state))
        robots[rid] = rs

    # Reconstruct continuous SIR counts, zone dwell times, and S-with-I exposure.
    # Group simultaneous timestamps so initial Start rows at t=0.2 are applied together.
    by_time: dict[float, list[dict[str, Any]]] = defaultdict(list)
    for row in entries:
        by_time[float(row["Time_Stamp"])].append(row)

    state: dict[int, str] = {}
    zone: dict[int, str] = {}
    sir_timeline: list[tuple[float, int, int, int, int, int]] = []
    zone_dwell_s: dict[str, float] = defaultdict(float)
    robot_zone_dwell: dict[int, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    exposure_s: dict[int, float] = defaultdict(float)

    prev_t: float | None = None
    for t in sorted(by_time):
        if prev_t is not None and t > prev_t:
            dt = t - prev_t
            infected_zones = {zone[r] for r, s in state.items() if s == "I"}
            for r, z in zone.items():
                zone_dwell_s[z] += dt
                robot_zone_dwell[r][z] += dt
                if state[r] == "S" and z in infected_zones:
                    exposure_s[r] += dt

        for row in by_time[t]:
            rid = int(row["ID"])
            state[rid] = str(row["SIR_State"])
            zone[rid] = str(row.get("Zone", "?"))

        counts = Counter(state.values())
        sir_timeline.append((t, counts["S"], counts["I"], counts["R"], counts["V"], counts["D"]))
        prev_t = t

    for rid in robot_ids:
        robots[rid].exposure_s = exposure_s[rid]
        robots[rid].zone_dwell_s = dict(robot_zone_dwell[rid])

    peak_infected = max(pt[2] for pt in sir_timeline)
    peak_times = [pt[0] for pt in sir_timeline if pt[2] == peak_infected]
    peak_start_t = peak_times[0]
    peak_end_t = peak_times[-1]

    seen_infected = False
    outbreak_end_t: float | None = None
    for t, _s, i_cnt, _r, _v, _d in sir_timeline:
        if i_cnt > 0:
            seen_infected = True
        elif seen_infected and i_cnt == 0:
            outbreak_end_t = t
            break

    infection_events = [e for e in entries if e.get("Event") == "Infection"]
    recovery_events = [e for e in entries if e.get("Event") == "Recovery"]
    death_events = [e for e in entries if e.get("Event") == "Death"]
    vaccination_events = [e for e in entries if e.get("Event") == "Vaccination"]
    infections_by_zone = Counter(str(e.get("Zone", "?")) for e in infection_events)
    deaths_by_zone = Counter(str(e.get("Zone", "?")) for e in death_events)
    vaccinations_by_zone = Counter(str(e.get("Zone", "?")) for e in vaccination_events)

    return RunAnalysis(
        path=path,
        entries=entries,
        start_t=start_t,
        end_t=end_t,
        duration_s=end_t - start_t,
        robot_ids=robot_ids,
        sir_timeline=sir_timeline,
        peak_infected=peak_infected,
        peak_start_t=peak_start_t,
        peak_end_t=peak_end_t,
        outbreak_end_t=outbreak_end_t,
        infections_by_zone=infections_by_zone,
        deaths_by_zone=deaths_by_zone,
        vaccinations_by_zone=vaccinations_by_zone,
        zone_dwell_s=dict(zone_dwell_s),
        robots=robots,
        infection_events=infection_events,
        recovery_events=recovery_events,
        death_events=death_events,
        vaccination_events=vaccination_events,
        inferred_transitions=inferred_transitions,
    )


def _model_label(run: RunAnalysis) -> str:
    has_v = any(p[4] for p in run.sir_timeline) or bool(run.vaccination_events)
    has_d = any(p[5] for p in run.sir_timeline) or bool(run.death_events)
    if has_v and has_d:
        return "SIRVD"
    if has_d:
        return "SIRD"
    if has_v:
        return "SIRV"
    return "SIR"


def _resolve_marker_times(
    run: RunAnalysis,
    scenario: str = "auto",
    lockdown_start_s: float | None = None,
    vax_start_s: float | None = None,
) -> tuple[float | None, float | None]:
    has_d = any(p[5] for p in run.sir_timeline) or bool(run.death_events)
    has_v = any(p[4] for p in run.sir_timeline) or bool(run.vaccination_events)

    resolved_lockdown = lockdown_start_s
    if resolved_lockdown is None:
        if scenario == "lockdown" or (
            scenario == "auto" and CONFIG_SCENARIO == "lockdown" and not has_d and not has_v
        ):
            resolved_lockdown = CONFIG_LOCKDOWN_START_S

    resolved_vax = vax_start_s
    if resolved_vax is None:
        if scenario == "vaccination" or (
            scenario == "auto" and (has_v or CONFIG_SCENARIO == "vaccination")
        ):
            resolved_vax = CONFIG_VAX_START_S

    return resolved_lockdown, resolved_vax


def _plot_sir_curves(
    ax: plt.Axes,
    run: RunAnalysis,
    lockdown_start_s: float | None = None,
    vax_start_s: float | None = None,
) -> None:
    ts = [p[0] for p in run.sir_timeline]
    s_vals = [p[1] for p in run.sir_timeline]
    i_vals = [p[2] for p in run.sir_timeline]
    r_vals = [p[3] for p in run.sir_timeline]
    v_vals = [p[4] for p in run.sir_timeline]
    d_vals = [p[5] for p in run.sir_timeline]

    ax.step(ts, s_vals, where="post", label="Susceptible (S)", color=SIR_COLORS["S"], linewidth=2.2)
    ax.step(ts, i_vals, where="post", label="Infected (I)", color=SIR_COLORS["I"], linewidth=2.4)
    ax.step(ts, r_vals, where="post", label="Recovered (R)", color=SIR_COLORS["R"], linewidth=2.2)
    if any(v_vals) or run.vaccination_events:
        ax.step(ts, v_vals, where="post", label="Vaccinated (V)", color=SIR_COLORS["V"], linewidth=2.2)
        ax.fill_between(ts, v_vals, step="post", color=SIR_COLORS["V"], alpha=0.10)
    if any(d_vals) or run.death_events:
        ax.step(ts, d_vals, where="post", label="Deceased (D)", color=SIR_COLORS["D"], linewidth=2.2)
        ax.fill_between(ts, d_vals, step="post", color=SIR_COLORS["D"], alpha=0.14)

    ax.fill_between(ts, i_vals, step="post", color=SIR_COLORS["I"], alpha=0.14)

    if lockdown_start_s is not None and 0 < lockdown_start_s <= run.end_t:
        ax.axvline(lockdown_start_s, color="#D97706", linestyle="--", linewidth=1.3, alpha=0.85)
        ax.text(
            lockdown_start_s + 2,
            len(run.robot_ids) * 0.92,
            f"Lockdown @ {lockdown_start_s:.0f}s",
            ha="left",
            va="top",
            fontsize=8,
            color="#B45309",
            fontweight="bold",
        )

    if vax_start_s is not None and 0 < vax_start_s <= run.end_t:
        ax.axvline(vax_start_s, color=SIR_COLORS["V"], linestyle=":", linewidth=1.3, alpha=0.85)
        zone_note = f" ({CONFIG_VAX_ZONE})" if CONFIG_VAX_ZONE else ""
        ax.text(
            vax_start_s + 2,
            len(run.robot_ids) * 0.82,
            f"Vaccination @ {vax_start_s:.0f}s{zone_note}",
            ha="left",
            va="top",
            fontsize=8,
            color=SIR_COLORS["V"],
            fontweight="bold",
        )

    if run.peak_infected > 0:
        ax.annotate(
            f"Peak I = {run.peak_infected}\n({run.peak_start_t:.0f}–{run.peak_end_t:.0f}s)",
            xy=(run.peak_start_t, run.peak_infected),
            xytext=(min(run.end_t * 0.68, run.peak_start_t + 30), run.peak_infected + 0.8),
            fontsize=8.5,
            fontweight="bold",
            color=SIR_COLORS["I"],
            arrowprops={"arrowstyle": "->", "color": SIR_COLORS["I"], "lw": 1.2},
            bbox={"boxstyle": "round,pad=0.25", "facecolor": "white", "edgecolor": SIR_COLORS["I"], "alpha": 0.9},
        )

    if run.outbreak_end_t is not None:
        ax.axvline(run.outbreak_end_t, color="#475569", linestyle="--", linewidth=1.1, alpha=0.8)
        ax.text(
            run.outbreak_end_t - 4,
            len(run.robot_ids) * 0.92,
            f"I=0 @ {run.outbreak_end_t:.0f}s",
            ha="right",
            va="top",
            fontsize=8,
            color="#334155",
        )

    ax.set_title(f"{_model_label(run)} Epidemic Curves Over Time", fontsize=11, fontweight="bold")
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Robot Count")
    ax.set_xlim(0, max(run.end_t * 1.02, 10))
    ax.set_ylim(-0.3, len(run.robot_ids) + 1.2)
    ax.grid(True, linestyle=":", alpha=0.5)
    ax.legend(loc="upper right", fontsize=8.5, framealpha=0.9)


def _plot_robot_timeline(ax: plt.Axes, run: RunAnalysis) -> None:
    y_positions = list(range(len(run.robot_ids)))
    y_labels = [f"Held-{rid} ({run.robots[rid].agent_type})" for rid in run.robot_ids]
    has_v = any(p[4] for p in run.sir_timeline) or bool(run.vaccination_events)
    has_d = any(p[5] for p in run.sir_timeline) or bool(run.death_events)

    for idx, rid in enumerate(run.robot_ids):
        rs = run.robots[rid]
        for seg_start, seg_end, st in rs.state_segments:
            width = max(seg_end - seg_start, 1.0)
            ax.barh(
                idx,
                width,
                left=seg_start,
                height=0.58,
                color=SIR_COLORS.get(st, "#94A3B8"),
                alpha=0.85,
                edgecolor="white",
                linewidth=0.6,
            )

        # Overlay zone-change dots along the bar
        for z_t, z_name in rs.zone_events[1:]:
            ax.scatter(
                z_t,
                idx,
                s=22,
                color=ZONE_COLORS.get(z_name, "#0F172A"),
                edgecolor="white",
                linewidth=0.6,
                zorder=4,
            )

        for inf_t in rs.infection_times:
            ax.scatter(inf_t, idx, marker="*", s=110, color="#FEF08A", edgecolor="#991B1B", linewidth=0.9, zorder=5)
        if rs.recovery_times:
            for rec_t in rs.recovery_times:
                ax.scatter(rec_t, idx, marker="D", s=42, color="white", edgecolor="#14532D", linewidth=1.1, zorder=5)
        elif rs.inferred_recovery_t is not None:
            ax.scatter(rs.inferred_recovery_t, idx, marker="d", s=42, color="white", edgecolor="#14532D", linewidth=1.1, zorder=5)
        death_t = rs.death_t if rs.death_t is not None else rs.inferred_death_t
        if death_t is not None:
            ax.scatter(death_t, idx, marker="X", s=75, color="#1E293B", edgecolor="white", linewidth=0.9, zorder=5)
        vax_t = rs.vaccination_t if rs.vaccination_t is not None else rs.inferred_vaccination_t
        if vax_t is not None:
            ax.scatter(vax_t, idx, marker="^", s=65, color="#EDE9FE", edgecolor="#5B21B6", linewidth=1.0, zorder=5)

    ax.set_yticks(y_positions)
    ax.set_yticklabels(y_labels, fontsize=8.5)
    ax.set_ylim(len(run.robot_ids) + 0.6, -0.7)
    ax.set_xlim(0, max(run.end_t * 1.02, 10))
    ax.set_xlabel("Time (s)")
    ax.set_title(f"Per-Robot {_model_label(run)} Timeline & Zone Changes", fontsize=11, fontweight="bold")
    ax.grid(True, axis="x", linestyle=":", alpha=0.5)

    legend_handles = [
        mpatches.Patch(color=SIR_COLORS["S"], label="S"),
        mpatches.Patch(color=SIR_COLORS["I"], label="I"),
        mpatches.Patch(color=SIR_COLORS["R"], label="R"),
    ]
    if has_v:
        legend_handles.append(mpatches.Patch(color=SIR_COLORS["V"], label="V"))
    if has_d:
        legend_handles.append(mpatches.Patch(color=SIR_COLORS["D"], label="D"))
    legend_handles.extend(
        [
            plt.Line2D([0], [0], marker="*", color="w", label="Infection", markerfacecolor="#FEF08A", markeredgecolor="#991B1B", markersize=9),
            plt.Line2D([0], [0], marker="D", color="w", label="Recovery", markerfacecolor="white", markeredgecolor="#14532D", markersize=6),
        ]
    )
    if has_v:
        legend_handles.append(
            plt.Line2D([0], [0], marker="^", color="w", label="Vaccination", markerfacecolor="#EDE9FE", markeredgecolor="#5B21B6", markersize=7)
        )
    if has_d:
        legend_handles.append(
            plt.Line2D([0], [0], marker="X", color="w", label="Death", markerfacecolor="#1E293B", markeredgecolor="white", markersize=7)
        )
    legend_handles.append(
        plt.Line2D([0], [0], marker="o", color="w", label="Zone change", markerfacecolor="#475569", markeredgecolor="white", markersize=6)
    )
    ncol = min(len(legend_handles), 5 if len(legend_handles) > 6 else 6)
    ax.legend(handles=legend_handles, loc="lower center", ncol=ncol, fontsize=7.5, framealpha=0.95)


def _plot_zone_hotspots(ax: plt.Axes, run: RunAnalysis) -> None:
    zones = [z for z in STANDARD_ZONES if z in run.zone_dwell_s or z in run.infections_by_zone]
    for z in sorted(set(run.zone_dwell_s) | set(run.infections_by_zone)):
        if z not in zones:
            zones.append(z)

    dwell_vals = [run.zone_dwell_s.get(z, 0.0) for z in zones]
    inf_vals = [run.infections_by_zone.get(z, 0) for z in zones]
    x = list(range(len(zones)))
    colors = [ZONE_COLORS.get(z, "#64748B") for z in zones]

    bars = ax.bar(x, dwell_vals, width=0.55, color=colors, alpha=0.82, edgecolor="#1E293B", linewidth=0.8)
    ax.set_xticks(x)
    ax.set_xticklabels(zones, fontsize=9.5)
    ax.set_ylabel("Total Dwell Time (robot-seconds)")
    ax.set_title("Zone Occupancy vs. Infection Hotspots", fontsize=11, fontweight="bold")
    ax.grid(True, axis="y", linestyle=":", alpha=0.5)

    total_dwell = sum(dwell_vals) or 1.0
    for bar, val in zip(bars, dwell_vals):
        pct = 100.0 * val / total_dwell
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            val + max(dwell_vals) * 0.02,
            f"{val:.0f}s\n({pct:.0f}%)",
            ha="center",
            va="bottom",
            fontsize=8,
            color="#1E293B",
        )

    ax.set_ylim(0, max(dwell_vals, default=10) * 1.24)

    ax2 = ax.twinx()
    ax2.plot(x, inf_vals, color="#111827", marker="o", linewidth=2.0, markersize=7, label="Infections")
    for xi, z, cnt in zip(x, zones, inf_vals):
        extra_lines = [f"{cnt} inf"]
        death_cnt = run.deaths_by_zone.get(z, 0)
        vax_cnt = run.vaccinations_by_zone.get(z, 0)
        if death_cnt > 0:
            extra_lines.append(f"{death_cnt} dead")
        if vax_cnt > 0:
            extra_lines.append(f"{vax_cnt} vax")
        ax2.annotate(
            "\n".join(extra_lines),
            xy=(xi, cnt),
            xytext=(0, 7),
            textcoords="offset points",
            ha="center",
            fontsize=8.5,
            fontweight="bold",
            color="#991B1B",
        )
    ax2.set_ylabel("Infection Events", color="#991B1B")
    ax2.set_ylim(-0.3, max(inf_vals, default=1) + 1.5)
    ax2.tick_params(axis="y", colors="#991B1B")


def _plot_exposure_and_mobility(ax: plt.Axes, run: RunAnalysis) -> None:
    y_pos = list(range(len(run.robot_ids)))
    labels = [f"Held-{rid} ({run.robots[rid].agent_type})" for rid in run.robot_ids]
    exposures = [run.robots[rid].exposure_s for rid in run.robot_ids]
    bar_colors = [SIR_COLORS.get(run.robots[rid].end_state, "#64748B") for rid in run.robot_ids]

    bars = ax.barh(y_pos, exposures, height=0.62, color=bar_colors, alpha=0.85, edgecolor="#1E293B", linewidth=0.6)
    ax.set_yticks(y_pos)
    ax.set_yticklabels(labels, fontsize=8.5)
    ax.invert_yaxis()
    ax.set_xlabel("S-with-I Co-Location Exposure (s)")
    ax.set_title("Exposure Time & Mobility by Robot", fontsize=11, fontweight="bold")
    ax.grid(True, axis="x", linestyle=":", alpha=0.5)

    max_exp = max(exposures, default=10.0) or 10.0
    ax.set_xlim(0, max_exp * 1.38)

    for bar, rid, exp in zip(bars, run.robot_ids, exposures):
        rs = run.robots[rid]
        tag = f"{exp:.0f}s | {rs.zone_changes} chg"
        if rs.start_state == "I":
            tag = f"Patient 0 | {rs.zone_changes} chg"
        ax.text(
            exp + max_exp * 0.02,
            bar.get_y() + bar.get_height() / 2,
            tag,
            va="center",
            ha="left",
            fontsize=8,
            color="#1E293B",
        )

    legend_handles = [
        mpatches.Patch(color=SIR_COLORS["R"], label="Ended R"),
        mpatches.Patch(color=SIR_COLORS["S"], label="Ended S"),
        mpatches.Patch(color=SIR_COLORS["I"], label="Ended I"),
    ]
    if any(r.end_state == "V" for r in run.robots.values()):
        legend_handles.insert(1, mpatches.Patch(color=SIR_COLORS["V"], label="Ended V"))
    if any(r.end_state == "D" for r in run.robots.values()):
        legend_handles.insert(1, mpatches.Patch(color=SIR_COLORS["D"], label="Ended D"))
    ax.legend(handles=legend_handles, loc="upper right", fontsize=8, framealpha=0.95)


def save_dashboard(
    run: RunAnalysis,
    out_dir: Path,
    split: bool = False,
    scenario: str = "auto",
    lockdown_start_s: float | None = None,
    vax_start_s: float | None = None,
) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    saved: list[Path] = []
    stem = run.path.stem
    resolved_lockdown, resolved_vax = _resolve_marker_times(
        run, scenario=scenario, lockdown_start_s=lockdown_start_s, vax_start_s=vax_start_s
    )

    fig, axes = plt.subplots(2, 2, figsize=(15, 10), dpi=160)
    _plot_sir_curves(axes[0, 0], run, lockdown_start_s=resolved_lockdown, vax_start_s=resolved_vax)
    _plot_robot_timeline(axes[0, 1], run)
    _plot_zone_hotspots(axes[1, 0], run)
    _plot_exposure_and_mobility(axes[1, 1], run)

    final_counts = Counter(r.end_state for r in run.robots.values())
    subtitle_parts = [
        run.path.name,
        f"Duration: {run.duration_s:.1f}s",
        f"Robots: {len(run.robot_ids)}",
        f"Infections: {len(run.infection_events)}",
    ]
    if run.death_events or final_counts["D"]:
        subtitle_parts.append(f"Deaths: {len(run.death_events)}")
    if run.vaccination_events or final_counts["V"]:
        subtitle_parts.append(f"Vaccinations: {len(run.vaccination_events)}")
    subtitle_parts.append(f"Peak I: {run.peak_infected}")
    final_parts = [f"S={final_counts['S']}", f"I={final_counts['I']}", f"R={final_counts['R']}"]
    if final_counts["V"] or run.vaccination_events:
        final_parts.append(f"V={final_counts['V']}")
    if final_counts["D"] or run.death_events:
        final_parts.append(f"D={final_counts['D']}")
    subtitle_parts.append("Final: " + ", ".join(final_parts))
    subtitle = "  |  ".join(subtitle_parts)

    fig.suptitle(subtitle, fontsize=12.5, fontweight="bold", y=0.985)
    fig.tight_layout(rect=(0, 0, 1, 0.96))

    dash_path = out_dir / f"{stem}_dashboard.png"
    fig.savefig(dash_path, dpi=160)
    plt.close(fig)
    saved.append(dash_path)

    if split:
        panel_specs = [
            (
                "sir_curves",
                lambda ax, r: _plot_sir_curves(
                    ax, r, lockdown_start_s=resolved_lockdown, vax_start_s=resolved_vax
                ),
            ),
            ("robot_timeline", _plot_robot_timeline),
            ("zone_hotspots", _plot_zone_hotspots),
            ("exposure_mobility", _plot_exposure_and_mobility),
        ]
        for suffix, fn in panel_specs:
            pfig, pax = plt.subplots(figsize=(9, 5.5), dpi=160)
            fn(pax, run)
            pfig.suptitle(run.path.name, fontsize=11, y=0.98)
            pfig.tight_layout(rect=(0, 0, 1, 0.95))
            out_path = out_dir / f"{stem}_{suffix}.png"
            pfig.savefig(out_path, dpi=160)
            plt.close(pfig)
            saved.append(out_path)

    return saved


def save_comparison(runs: list[RunAnalysis], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    has_vax = any(any(p[4] for p in run.sir_timeline) for run in runs)
    has_deaths = any(any(p[5] for p in run.sir_timeline) for run in runs)
    panels = [
        ("Infected (I) Comparison Across Runs", "Infected Robots", 2),
        ("Recovered (R) Comparison Across Runs", "Recovered Robots", 3),
    ]
    if has_vax:
        panels.append(("Vaccinated (V) Comparison Across Runs", "Vaccinated Robots", 4))
    if has_deaths:
        panels.append(("Deceased (D) Comparison Across Runs", "Deceased Robots", 5))

    fig, axes = plt.subplots(1, len(panels), figsize=(7 * len(panels), 5.5), dpi=160)
    if len(panels) == 1:
        axes = [axes]

    for ax, (title, ylabel, idx) in zip(axes, panels):
        for run in runs:
            ts = [p[0] for p in run.sir_timeline]
            vals = [p[idx] for p in run.sir_timeline]
            label = f"{run.path.stem} (N={len(run.robot_ids)}, peak I={run.peak_infected})"
            ax.step(ts, vals, where="post", linewidth=2.0, label=label)
        ax.set_title(title, fontsize=11, fontweight="bold")
        ax.set_xlabel("Time (s)")
        ax.set_ylabel(ylabel)
        ax.grid(True, linestyle=":", alpha=0.5)
        ax.legend(fontsize=8)

    fig.tight_layout()
    out_path = out_dir / "runs_comparison.png"
    fig.savefig(out_path, dpi=160)
    plt.close(fig)
    return out_path


def print_summary(run: RunAnalysis) -> None:
    final_counts = Counter(r.end_state for r in run.robots.values())
    print(f"\n=== {run.path.name} ===")
    print(
        f"Duration: {run.start_t:.1f}s -> {run.end_t:.1f}s ({run.duration_s:.1f}s) | "
        f"Robots: {len(run.robot_ids)} | Entries: {len(run.entries)}"
    )
    event_parts = [
        f"Infections: {len(run.infection_events)}",
        f"Recoveries: {len(run.recovery_events)}",
    ]
    if run.death_events or final_counts["D"]:
        event_parts.append(f"Deaths: {len(run.death_events)}")
    if run.vaccination_events or final_counts["V"]:
        event_parts.append(f"Vaccinations: {len(run.vaccination_events)}")
    event_parts.append(f"Peak I: {run.peak_infected} ({run.peak_start_t:.1f}s–{run.peak_end_t:.1f}s)")
    event_parts.append(
        f"Outbreak ended: {f'{run.outbreak_end_t:.1f}s' if run.outbreak_end_t is not None else 'still active'}"
    )
    print(" | ".join(event_parts))
    print(
        f"Final {_model_label(run)}: S={final_counts['S']}, I={final_counts['I']}, "
        f"R={final_counts['R']}, V={final_counts['V']}, D={final_counts['D']}"
    )
    if run.infections_by_zone:
        z_str = ", ".join(f"{z}: {c}" for z, c in run.infections_by_zone.most_common())
        print(f"Infections by zone: {z_str}")
    if run.deaths_by_zone:
        d_str = ", ".join(f"{z}: {c}" for z, c in run.deaths_by_zone.most_common())
        print(f"Deaths by zone: {d_str}")
    if run.vaccinations_by_zone:
        v_str = ", ".join(f"{z}: {c}" for z, c in run.vaccinations_by_zone.most_common())
        print(f"Vaccinations by zone: {v_str}")
    if run.inferred_transitions:
        print("Inferred transitions (missed explicit event):")
        for t, rid, trans, ev, zn in run.inferred_transitions:
            print(f"  t={t:.1f}s Held-{rid}: {trans} via {ev} in {zn}")


def find_latest_run(logs_dir: Path, min_entries: int = 20) -> Path:
    candidates = sorted(logs_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not candidates:
        raise FileNotFoundError(f"No JSON run logs found in {logs_dir}")
    for path in candidates:
        try:
            entries = load_run_entries(path)
            if len(entries) >= min_entries:
                return path
        except Exception:
            continue
    return candidates[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Analyze LEGO SPIKE SIR simulation logs and generate PNG graphs."
    )
    parser.add_argument(
        "files",
        nargs="*",
        type=Path,
        help="Path(s) to run JSON file(s). Defaults to the latest full run in logs/.",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Process all non-trivial JSON logs in --logs-dir.",
    )
    parser.add_argument(
        "--logs-dir",
        type=Path,
        default=Path("logs"),
        help="Directory containing run JSON logs (default: logs).",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("graphs"),
        help="Directory where PNG graphs are saved (default: graphs).",
    )
    parser.add_argument(
        "--split",
        action="store_true",
        help="Also save each dashboard panel as an individual PNG.",
    )
    parser.add_argument(
        "--compare",
        action="store_true",
        help="Generate a multi-run comparison chart when 2+ runs are provided.",
    )
    parser.add_argument(
        "--min-entries",
        type=int,
        default=20,
        help="Minimum valid telemetry entries for --all / auto-latest selection (default: 20).",
    )
    parser.add_argument(
        "--scenario",
        choices=("auto",) + SCENARIO_CHOICES,
        default="auto",
        help="Scenario annotation mode for optional reference lines (default: auto).",
    )
    parser.add_argument(
        "--lockdown-start",
        type=float,
        default=None,
        help="Explicit lockdown start time (seconds) to mark on the curve.",
    )
    parser.add_argument(
        "--vax-start",
        type=float,
        default=None,
        help="Explicit vaccination campaign start time (seconds) to mark on the curve.",
    )
    args = parser.parse_args(argv)

    if args.all:
        paths = sorted(args.logs_dir.glob("*.json"))
    elif args.files:
        paths = args.files
    else:
        paths = [find_latest_run(args.logs_dir, min_entries=args.min_entries)]

    analyzed: list[RunAnalysis] = []
    for path in paths:
        try:
            entries = load_run_entries(path)
            if args.all and len(entries) < args.min_entries:
                continue
            run = analyze_run(path)
        except Exception as exc:
            print(f"[skip] {path}: {exc}")
            continue
        analyzed.append(run)
        print_summary(run)
        saved = save_dashboard(
            run,
            args.out_dir,
            split=args.split,
            scenario=args.scenario,
            lockdown_start_s=args.lockdown_start,
            vax_start_s=args.vax_start,
        )
        for out_path in saved:
            print(f"  saved -> {out_path}")

    if args.compare and len(analyzed) >= 2:
        comp_path = save_comparison(analyzed, args.out_dir)
        print(f"\nComparison chart saved -> {comp_path}")

    return 0 if analyzed else 1


if __name__ == "__main__":
    raise SystemExit(main())
