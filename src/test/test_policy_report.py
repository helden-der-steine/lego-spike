#!/usr/bin/env python3
"""Unit tests for telemetry preprocessing, integrity filtering, selection, and exposure."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

SRC_DIR = Path(__file__).resolve().parents[1]
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from host.plot_runs import analyze_run
from host.policy_report import (
    _build_record,
    _eligibility_issue,
    _raw_integrity_issue,
    _select_best_five,
    compute_exposure_episodes,
    preprocess_entries,
)


def _synthetic_run(
    path: Path,
    *,
    duration_s: float = 180.0,
    dropout_robot: int | None = None,
    still_infected: bool = False,
    zone_changes: int = 20,
) -> Path:
    entries = []
    for rid in range(1, 11):
        state = "I" if rid == 2 else "S"
        entries.append(
            {
                "Time_Stamp": 0.2,
                "ID": rid,
                "Event": "Start",
                "Zone": "Red" if rid in (1, 2) else "Blue",
                "SIR_State": state,
                "Contact_ID": "—",
                "Agent_Type": "A" if rid <= 4 else "B",
                "Vaccinated": "No",
            }
        )

    entries.append(
        {
            "Time_Stamp": 35.2,
            "ID": 1,
            "Event": "Infection",
            "Zone": "Red",
            "SIR_State": "I",
            "Contact_ID": 2,
            "Agent_Type": "A",
            "Vaccinated": "No",
        }
    )
    entries.append(
        {
            "Time_Stamp": 10.2,
            "ID": 3,
            "Event": "change_zone",
            "Zone": "Red",
            "SIR_State": "S",
            "Contact_ID": "—",
            "Agent_Type": "A",
            "Vaccinated": "No",
        }
    )
    entries.append(
        {
            "Time_Stamp": 25.2,
            "ID": 3,
            "Event": "change_zone",
            "Zone": "Green",
            "SIR_State": "S",
            "Contact_ID": "—",
            "Agent_Type": "A",
            "Vaccinated": "No",
        }
    )

    for step in range(max(0, zone_changes - 2)):
        rid = 4 + (step % 6)
        zone = "Yellow" if (step // 6) % 2 == 0 else "Blue"
        entries.append(
            {
                "Time_Stamp": 40.2 + step * 2.0,
                "ID": rid,
                "Event": "change_zone",
                "Zone": zone,
                "SIR_State": "S",
                "Contact_ID": "—",
                "Agent_Type": "B",
                "Vaccinated": "No",
            }
        )

    entries.append(
        {
            "Time_Stamp": 120.2,
            "ID": 2,
            "Event": "Recovery",
            "Zone": "Red",
            "SIR_State": "R",
            "Contact_ID": "—",
            "Agent_Type": "A",
            "Vaccinated": "No",
        }
    )
    if not still_infected:
        entries.append(
            {
                "Time_Stamp": 155.2,
                "ID": 1,
                "Event": "Recovery",
                "Zone": "Red",
                "SIR_State": "R",
                "Contact_ID": "—",
                "Agent_Type": "A",
                "Vaccinated": "No",
            }
        )

    for rid in range(1, 11):
        if dropout_robot == rid:
            continue
        final_state = "I" if (still_infected and rid == 1) else ("R" if rid in (1, 2) else "S")
        entries.append(
            {
                "Time_Stamp": duration_s + 0.2,
                "ID": rid,
                "Event": "Sample",
                "Zone": "Red" if rid in (1, 2) else "Blue",
                "SIR_State": final_state,
                "Contact_ID": "—",
                "Agent_Type": "A" if rid <= 4 else "B",
                "Vaccinated": "No",
            }
        )

    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


class TestPolicyReport(unittest.TestCase):
    def test_preprocess_repairs_offset_border_flicker_and_missed_recovery(self) -> None:
        raw = [
            {"Time_Stamp": 0.2, "ID": 2, "Event": "Start", "Zone": "0", "SIR_State": "I", "Agent_Type": "A", "Vaccinated": "No"},
            {"Time_Stamp": 5.2, "ID": 2, "Event": "change_zone", "Zone": "Green", "SIR_State": "I", "Agent_Type": "A", "Vaccinated": "No"},
            {"Time_Stamp": 10.2, "ID": 2, "Event": "change_zone", "Zone": "Yellow", "SIR_State": "I", "Agent_Type": "A", "Vaccinated": "No"},
            {"Time_Stamp": 10.5, "ID": 2, "Event": "change_zone", "Zone": "Red", "SIR_State": "I", "Agent_Type": "A", "Vaccinated": "No"},
            {"Time_Stamp": 120.5, "ID": 2, "Event": "Sample", "Zone": "Red", "SIR_State": "R", "Agent_Type": "A", "Vaccinated": "No"},
        ]
        cleaned, stats = preprocess_entries(raw)
        self.assertEqual(stats.start_offset_s, 0.2)
        self.assertEqual(stats.fixed_invalid_zone, 1)
        self.assertEqual(stats.collapsed_seam_flicker, 1)
        self.assertEqual(stats.dropped_roundtrip_zone, 1)
        self.assertEqual(stats.reconstructed_recovery, 1)
        self.assertEqual(cleaned[0]["Time_Stamp"], 0.0)
        self.assertEqual(cleaned[0]["Zone"], "Green")
        rec_rows = [r for r in cleaned if r.get("Event") == "Recovery"]
        self.assertEqual(len(rec_rows), 1)
        self.assertEqual(rec_rows[0]["Time_Stamp"], 120.0)

    def test_raw_integrity_rejects_duplicates_and_post_stop_bleed(self) -> None:
        seen: set[str] = set()
        payload = [{"Time_Stamp": 0.2, "ID": 1, "Event": "Start", "Zone": "Red", "SIR_State": "S"}]
        raw_bytes = json.dumps(payload).encode("utf-8")
        self.assertIsNone(_raw_integrity_issue(payload, seen, raw_bytes))
        self.assertIn("duplicate", _raw_integrity_issue(payload, seen, raw_bytes) or "")

        bleed = [{"Time_Stamp": 215.1, "ID": 1, "Event": "Sample", "Zone": "Red", "SIR_State": "R"}]
        bleed_bytes = json.dumps(bleed).encode("utf-8")
        self.assertIn("post-STOP bleed", _raw_integrity_issue(bleed, seen, bleed_bytes) or "")

    def test_eligibility_rejects_dropout_active_and_low_mobility(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            good, _ = _build_record("default", _synthetic_run(tmp_dir / "good.json"), tmp_dir / "good_p.json")
            self.assertIsNone(_eligibility_issue(good))

            dropout, _ = _build_record("default", _synthetic_run(tmp_dir / "drop.json", dropout_robot=8), tmp_dir / "drop_p.json")
            self.assertIn("dropped", _eligibility_issue(dropout) or "")

            active, _ = _build_record("default", _synthetic_run(tmp_dir / "active.json", still_infected=True), tmp_dir / "active_p.json")
            self.assertIn("still active", _eligibility_issue(active) or "")

            low_mob, _ = _build_record("default", _synthetic_run(tmp_dir / "lowmob.json", zone_changes=4), tmp_dir / "low_p.json")
            self.assertIn("low mobility", _eligibility_issue(low_mob) or "")

    def test_exposure_episodes_track_sub30_and_infected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = _synthetic_run(Path(tmp) / "ep.json")
            cleaned, _ = preprocess_entries(json.loads(path.read_text(encoding="utf-8")))
            prep_path = Path(tmp) / "ep_p.json"
            prep_path.write_text(json.dumps(cleaned), encoding="utf-8")
            run = analyze_run(prep_path)
            episodes = compute_exposure_episodes(run)
            inf_eps = [ep for ep in episodes if ep.infected]
            safe_eps = [ep for ep in episodes if not ep.infected]
            self.assertEqual(len(inf_eps), 1)
            self.assertAlmostEqual(inf_eps[0].duration_s, 35.0, places=1)
            self.assertTrue(any(14.0 <= ep.duration_s <= 16.0 for ep in safe_eps))

    def test_select_best_five_prefers_clean_distinct_tiers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            records = []
            for idx in range(7):
                rec, _ = _build_record("deadly_illness", _synthetic_run(tmp_dir / f"r{idx}.json"), tmp_dir / f"rp{idx}.json")
                rec.ever_infected = 3 + idx
                rec.final_deceased = 1 if idx != 2 else 0
                records.append(rec)
            picked = _select_best_five(records)
            self.assertEqual(len(picked), 5)
            self.assertEqual(len({r.ever_infected for r in picked}), 5)


if __name__ == "__main__":
    unittest.main()
