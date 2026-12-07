#!/usr/bin/env python3
from enum import Enum
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock

SRC_DIR = Path(__file__).resolve().parents[1]
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

# Mock Pybricks modules for host PC testing
for mod in [
    "pybricks",
    "pybricks.hubs",
    "pybricks.pupdevices",
    "pybricks.parameters",
    "pybricks.robotics",
    "pybricks.tools",
    "pybricks.geometry",
]:
    sys.modules[mod] = MagicMock()


class MockMatrix:
    def __init__(self, grid):
        self.grid = grid


sys.modules["pybricks.tools"].Matrix = MockMatrix
sys.modules["pybricks.geometry"].Matrix = MockMatrix

from enum import Enum

from host.ble_codec import PybricksValueType, decode_pybricks_payload, encode_pybricks_payload
from host.central_hub import CentralHub
from host.log_saver import save_json_log
from robot.hardware import ICON_D, ICON_I, ICON_R, ICON_S, ICON_V, detect_zone
from robot.navigation import (
    BACKUP_DURATION_MS,
    DRIVE_SPEED_MM_S,
    EDGE_CONFIRM_MS,
    OBSTACLE_CLEAR_SAMPLES,
    OBSTACLE_RESUME_MM,
    OBSTACLE_STOP_MM,
    VALID_ZONES,
    ZONE_DEBOUNCE_SAMPLES,
    ZoneNavigator,
    is_zone_transition_allowed,
    pick_edge_turn_angle,
)
from robot.sir_simulation import SIRSimulation
from shared.enums import (
    AgentType,
    ControlCommand,
    EventName,
    NavState,
    SIRState,
    Scenario,
    ScenarioCode,
    VaccinatedStatus,
    Zone,
)
from shared.protocol import (
    CONTROL_CHANNEL,
    ROBOT_CHANNELS,
    event_code_from_name,
    event_name_from_code,
)
from shared.sim_config import (
    ENABLE_MOVEMENT,
    INFECTION_CHECK_INTERVAL_MS,
    INFECTION_CONTACT_MS,
    INFECTION_PROB_PER_SEC,
    LOG_INTERVAL_MS,
    RECOVERY_DURATION_MS,
    ROBOT_STATS,
    config_from_hub_name,
    get_robot_stats,
    parse_robot_id,
)


class TestPybricksAgent(unittest.TestCase):
    def test_icons_dimensions(self):
        self.assertEqual(CONTROL_CHANNEL, 0)
        for name, icon in [("ICON_I", ICON_I), ("ICON_S", ICON_S), ("ICON_R", ICON_R), ("ICON_V", ICON_V)]:
            self.assertEqual(len(icon.grid), 5, f"{name} must have 5 rows")
            for row in icon.grid:
                self.assertEqual(len(row), 5, f"Each row in {name} must have 5 columns")
                for val in row:
                    self.assertIn(val, (0, 100), f"Pixel in {name} must be 0 or 100")

    def test_enums_are_stdlib_enums_on_host(self):
        from dataclasses import MISSING, fields, is_dataclass
        import shared.models as models

        for enum_cls in (
            AgentType,
            Zone,
            Scenario,
            ScenarioCode,
            SIRState,
            VaccinatedStatus,
            ControlCommand,
            EventName,
            NavState,
            PybricksValueType,
        ):
            self.assertTrue(issubclass(enum_cls, Enum), f"{enum_cls.__name__} must be an Enum on host")

        # Every dataclass in shared.models must define defaults on all fields for MicroPython _compat
        for attr_name in dir(models):
            obj = getattr(models, attr_name)
            if isinstance(obj, type) and is_dataclass(obj):
                for f in fields(obj):
                    self.assertIsNot(f.default, MISSING, f"{obj.__name__}.{f.name} must define a default")

    def test_encode_decode_roundtrip_channel_zero_and_telemetry(self):
        # Channel 0 START (1) and STOP (2)
        p_start = encode_pybricks_payload(0, ControlCommand.START)
        ch, vals = decode_pybricks_payload(p_start)
        self.assertEqual(ch, 0)
        self.assertEqual(vals, [1])

        p_stop = encode_pybricks_payload(0, ControlCommand.STOP)
        ch, vals = decode_pybricks_payload(p_stop)
        self.assertEqual(ch, 0)
        self.assertEqual(vals, [2])

        # Telemetry tuple on Channel 3: (robot_id, elapsed_s, sir_state, zone, seq_num)
        p_tel = encode_pybricks_payload(3, (3, 4.0, "S", "0", 5))
        ch, vals = decode_pybricks_payload(p_tel)
        self.assertEqual(ch, 3)
        self.assertEqual(vals, [3, 4.0, "S", "0", 5])

    def test_protocol_event_mapping_roundtrip(self):
        for event_name in ("Sample", "Start", "change_zone", "Infection", "Recovery"):
            code = event_code_from_name(event_name)
            self.assertEqual(event_name_from_code(code), event_name)

    def test_save_json_log(self):
        sample_dump = """
=== JSON LOG DUMP START ===
[{"Time_Stamp": 0.0, "ID": 1, "Event": "Start", "Zone": "0", "SIR_State": "I", "Contact_ID": "—", "Agent_Type": "A", "Vaccinated": "No"}]
=== JSON LOG DUMP END ===
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            filepath = save_json_log(sample_dump, output_dir=tmpdir)
            self.assertIsNotNone(filepath)
            assert filepath is not None
            self.assertTrue(filepath.exists())
            with filepath.open("r", encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["SIR_State"], "I")

            # Malformed or non-array payloads must fail gracefully
            self.assertIsNone(save_json_log("[not valid json]", output_dir=tmpdir))
            self.assertIsNone(save_json_log("no json brackets here", output_dir=tmpdir))

    def test_central_hub_channels_1_to_10_and_deduplication(self):
        self.assertEqual(CONTROL_CHANNEL, 0)
        self.assertEqual(set(ROBOT_CHANNELS), set(range(1, 11)))

        with tempfile.TemporaryDirectory() as tmpdir:
            hub = CentralHub(output_dir=tmpdir)

            # Channel 0, Channel 11, and boolean-leading packets must be ignored
            hub.handle_broadcast_packet(0, [1])
            hub.handle_broadcast_packet(11, [11, 1.0, "I", "0", 1])
            hub.handle_broadcast_packet(1, [True, 1.0, "I", "0", 1])
            self.assertEqual(len(hub.current_run_entries), 0)

            # Standby heartbeat on Channel 1
            hub.handle_broadcast_packet(1, ["STANDBY", 1, "I"])
            self.assertIn(1, hub.standby_robots)

            # Valid telemetry on Channels 1, 2, 10
            hub.handle_broadcast_packet(1, [1, 1.0, "I", "0", 1])
            hub.handle_broadcast_packet(2, [2, 1.0, "S", "0", 1])
            hub.handle_broadcast_packet(10, [10, 1.0, "S", "0", 1])

            # Duplicate packet on Channel 1 (seq_num=1) ignored
            hub.handle_broadcast_packet(1, [1, 1.0, "I", "0", 1])

            self.assertEqual(len(hub.current_run_entries), 3)
            saved_path = hub.save_run()
            self.assertIsNotNone(saved_path)
            assert saved_path is not None
            with saved_path.open("r", encoding="utf-8") as f:
                saved_data = json.load(f)
            self.assertEqual(len(saved_data), 3)
            by_id = {row["ID"]: row for row in saved_data}
            self.assertEqual(by_id[1]["Agent_Type"], "A")
            self.assertEqual(by_id[2]["Agent_Type"], "A")
            self.assertEqual(by_id[10]["Agent_Type"], "B")

    def test_config_from_hub_name(self):
        from dataclasses import is_dataclass
        from shared.models import RobotConfig

        self.assertEqual(len(ROBOT_STATS), 11)
        self.assertIsNone(ROBOT_STATS[0])
        for rid in range(1, 11):
            self.assertTrue(is_dataclass(ROBOT_STATS[rid]))
            self.assertIsInstance(ROBOT_STATS[rid], RobotConfig)
            self.assertIn(ROBOT_STATS[rid].agent_type, ("A", "B"))
            self.assertIsInstance(ROBOT_STATS[rid].initial_infected, bool)
            self.assertIn(ROBOT_STATS[rid].vaccinated_label(), ("Yes", "No"))

        self.assertEqual(parse_robot_id("Held 1"), 1)
        self.assertEqual(parse_robot_id("Held 10"), 10)
        self.assertEqual(parse_robot_id("", default=1), 1)

        self.assertEqual(config_from_hub_name("Held 1"), (1, "A", False))
        self.assertEqual(config_from_hub_name("Held 2"), (2, "A", True))
        self.assertEqual(config_from_hub_name("Held 4"), (4, "A", False))
        self.assertEqual(config_from_hub_name("Held 5"), (5, "B", False))
        self.assertEqual(config_from_hub_name("Held 10"), (10, "B", False))

    def test_zone_transitions_and_turn_directions(self):
        self.assertTrue(ENABLE_MOVEMENT)
        self.assertLessEqual(DRIVE_SPEED_MM_S, 50)
        self.assertEqual(VALID_ZONES, ("Yellow", "Blue", "Green", "Red"))

        # Any valid zone may transition to any other valid zone (no agent-type zone restriction)
        for cur in VALID_ZONES:
            self.assertFalse(is_zone_transition_allowed(cur, cur))
            self.assertFalse(is_zone_transition_allowed(cur, None))
            for other in VALID_ZONES:
                if other != cur:
                    self.assertTrue(is_zone_transition_allowed(cur, other))

        # Initial unknown zone '0' allows entering any valid zone
        for z in VALID_ZONES:
            self.assertTrue(is_zone_transition_allowed("0", z))

        # Edge/obstacle turn angles: 45..110 deg, clockwise (+) for A, counter-clockwise (-) for B
        for _ in range(50):
            ang_a = pick_edge_turn_angle("A")
            self.assertGreaterEqual(ang_a, 45)
            self.assertLessEqual(ang_a, 110)
            ang_b = pick_edge_turn_angle("B")
            self.assertLessEqual(ang_b, -45)
            self.assertGreaterEqual(ang_b, -110)

    def test_zone_navigator_transitions_and_edge_bounces(self):
        class FakeDriveBase:
            def __init__(self):
                self.drives = []
                self.turns = []
                self.stops = 0
                self.is_done = False

            def settings(self, *args, **kwargs):
                pass

            def drive(self, speed, turn_rate):
                self.drives.append((speed, turn_rate))

            def turn(self, angle, wait=True):
                self.turns.append((angle, wait))
                self.is_done = False

            def done(self):
                return self.is_done

            def stop(self):
                self.stops += 1

        # 1. Type A can freely move to any zone (both Yellow -> Red and Yellow -> Blue)
        db_a = FakeDriveBase()
        nav_a = ZoneNavigator("A", drive_base_obj=db_a, has_color_sensor=True)
        nav_a.start(now_ms=0)
        self.assertEqual(db_a.drives[-1], (DRIVE_SPEED_MM_S, 0))

        t = 0
        for i in range(ZONE_DEBOUNCE_SAMPLES):
            t += 20
            res = nav_a.step(t, "Yellow", "Red")
            if i < ZONE_DEBOUNCE_SAMPLES - 1:
                self.assertIsNone(res)
            else:
                self.assertEqual(res, "Red")
        self.assertEqual(nav_a.state, "DRIVE")
        self.assertEqual(len(db_a.turns), 0)

        # Crossing a seam (< EDGE_CONFIRM_MS) into another zone commits without backing up
        for _ in range(4):
            t += 20
            self.assertIsNone(nav_a.step(t, "Yellow", None))
            self.assertEqual(nav_a.state, "DRIVE")
        for i in range(ZONE_DEBOUNCE_SAMPLES):
            t += 20
            res = nav_a.step(t, "Yellow", "Blue")
            if i < ZONE_DEBOUNCE_SAMPLES - 1:
                self.assertIsNone(res)
            else:
                self.assertEqual(res, "Blue")
        self.assertEqual(nav_a.state, "DRIVE")

        # Brief seam misclassification (< ZONE_DEBOUNCE_SAMPLES) does not commit the wrong zone
        self.assertIsNone(nav_a.step(t + 20, "Green", "Yellow"))
        self.assertIsNone(nav_a.step(t + 40, "Green", "Yellow"))
        self.assertEqual(nav_a.state, "DRIVE")
        for i in range(ZONE_DEBOUNCE_SAMPLES):
            res = nav_a.step(t + 60 + i * 20, "Green", "Red")
        self.assertEqual(res, "Red")

        # Type A hitting outer edge backs up and turns CW (+45..+110)
        t += 200
        nav_a.step(t, "Red", None)
        self.assertEqual(nav_a.state, "DRIVE")
        t += EDGE_CONFIRM_MS
        nav_a.step(t, "Red", None)
        self.assertEqual(nav_a.state, "BACKUP")
        self.assertEqual(db_a.drives[-1], (-DRIVE_SPEED_MM_S, 0))

        t += BACKUP_DURATION_MS
        nav_a.step(t, "Red", "Red")
        self.assertEqual(nav_a.state, "TURN")
        self.assertEqual(len(db_a.turns), 1)
        turn_angle, wait_flag = db_a.turns[-1]
        self.assertFalse(wait_flag)
        self.assertTrue(45 <= turn_angle <= 110)

        # Complete turn -> resumes slow forward drive
        db_a.is_done = True
        t += 200
        nav_a.step(t, "Red", "Red")
        self.assertEqual(nav_a.state, "DRIVE")
        self.assertEqual(db_a.drives[-1], (DRIVE_SPEED_MM_S, 0))

        # 2. Type B can also enter any zone freely; hitting outer edge backs up and turns CCW (-45..-110)
        db_b = FakeDriveBase()
        nav_b = ZoneNavigator("B", drive_base_obj=db_b, has_color_sensor=True)
        nav_b.start(now_ms=0)
        for i in range(ZONE_DEBOUNCE_SAMPLES):
            res = nav_b.step(20 + i * 20, "Yellow", "Blue")
        self.assertEqual(res, "Blue")
        self.assertEqual(nav_b.state, "DRIVE")

        nav_b.step(100, "Red", None)
        self.assertEqual(nav_b.state, "DRIVE")
        t = 100 + EDGE_CONFIRM_MS
        nav_b.step(t, "Red", None)
        self.assertEqual(nav_b.state, "BACKUP")
        # Re-enters Red during backup, then hits opposite border -> turns immediately
        t += 20
        nav_b.step(t, "Red", "Red")
        t += 20
        nav_b.step(t, "Red", "Yellow")
        self.assertEqual(nav_b.state, "TURN")
        self.assertTrue(-110 <= db_b.turns[-1][0] <= -45)

        # 3. No color sensor: None must not trigger edge bounces
        db_none = FakeDriveBase()
        nav_none = ZoneNavigator("A", drive_base_obj=db_none, has_color_sensor=False)
        nav_none.start(now_ms=0)
        for i in range(10):
            nav_none.step(i * 20, "Yellow", None)
        self.assertEqual(nav_none.state, "DRIVE")
        self.assertEqual(len(db_none.turns), 0)

        # 4. Distance sensor obstacle stop, backup, and turn away (80 mm / 100 mm thresholds)
        self.assertEqual(OBSTACLE_STOP_MM, 80)
        self.assertEqual(OBSTACLE_RESUME_MM, 100)
        self.assertEqual(OBSTACLE_CLEAR_SAMPLES, 3)
        db_obs = FakeDriveBase()
        nav_obs = ZoneNavigator("A", drive_base_obj=db_obs, has_color_sensor=True)
        nav_obs.start(now_ms=0)
        stops_before = db_obs.stops
        nav_obs.step(20, "Red", "Red", distance_mm=OBSTACLE_STOP_MM - 10)
        self.assertEqual(nav_obs.state, "OBSTACLE_BACKUP")
        self.assertEqual(db_obs.stops, stops_before + 1)
        self.assertEqual(db_obs.drives[-1], (-DRIVE_SPEED_MM_S, 0))
        self.assertEqual(len(db_obs.turns), 0)

        # Still inside hysteresis band (< 100 mm) -> keeps backing up
        nav_obs.step(40, "Red", "Red", distance_mm=OBSTACLE_RESUME_MM - 5)
        self.assertEqual(nav_obs.state, "OBSTACLE_BACKUP")
        self.assertEqual(db_obs.drives[-1], (-DRIVE_SPEED_MM_S, 0))

        # Obstacle cleared (>= 100 mm) for OBSTACLE_CLEAR_SAMPLES -> transitions to TURN away
        for i in range(OBSTACLE_CLEAR_SAMPLES):
            nav_obs.step(60 + i * 20, "Red", "Red", distance_mm=OBSTACLE_RESUME_MM)
        self.assertEqual(nav_obs.state, "TURN")
        self.assertEqual(len(db_obs.turns), 1)
        self.assertTrue(45 <= db_obs.turns[-1][0] <= 110)

        # Complete turn -> resumes forward drive
        db_obs.is_done = True
        nav_obs.step(300, "Red", "Red", distance_mm=OBSTACLE_RESUME_MM)
        self.assertEqual(nav_obs.state, "DRIVE")
        self.assertEqual(db_obs.drives[-1], (DRIVE_SPEED_MM_S, 0))

    def test_detect_zone_new_paper_hsv(self):
        class FakeHSV:
            def __init__(self, h, s, v):
                self.h, self.s, self.v = h, s, v

        class FakeSensor:
            def __init__(self, h, s, v):
                self._hsv = FakeHSV(h, s, v)

            def hsv(self):
                return self._hsv

        # Green readings from log
        for hsv in [(123, 57, 30), (120, 55, 30), (123, 55, 31)]:
            self.assertEqual(detect_zone(FakeSensor(*hsv)), "Green")

        # Blue readings from log
        for hsv in [(200, 89, 35), (199, 89, 30), (200, 89, 33)]:
            self.assertEqual(detect_zone(FakeSensor(*hsv)), "Blue")

        # Yellow readings from log
        for hsv in [(33, 79, 80), (32, 79, 58), (32, 79, 57)]:
            self.assertEqual(detect_zone(FakeSensor(*hsv)), "Yellow")

        # Red readings from log
        for hsv in [(356, 92, 35), (354, 92, 35), (356, 91, 35)]:
            self.assertEqual(detect_zone(FakeSensor(*hsv)), "Red")

        # Dark background / edge / neutral grey-white table readings -> None
        for hsv in [
            (40, 11, 15),
            (10, 5, 15),
            (60, 5, 15),
            (10, 0, 0),
            (120, 55, 1),
            (240, 100, 0),
            (180, 100, 0),
            (0, 92, 7),
            (354, 92, 10),
            (40, 10, 80),
            (200, 15, 70),
            (120, 18, 50),
        ]:
            self.assertIsNone(detect_zone(FakeSensor(*hsv)))

        # Full 0..360 hue wheel has no dead-zones for bright saturated mats
        for hue in range(361):
            self.assertIn(detect_zone(FakeSensor(hue, 50, 40)), VALID_ZONES)

        # Shadow/glare tolerance inside zones (lower S and V still classify)
        self.assertEqual(detect_zone(FakeSensor(355, 40, 22)), "Red")
        self.assertEqual(detect_zone(FakeSensor(65, 40, 30)), "Yellow")
        self.assertEqual(detect_zone(FakeSensor(85, 30, 22)), "Green")
        self.assertEqual(detect_zone(FakeSensor(250, 40, 22)), "Blue")

    def test_logging_interval_and_infection_timing(self):
        import robot.sir_simulation as sir_simulation

        self.assertEqual(LOG_INTERVAL_MS, 5000)
        self.assertEqual(INFECTION_CONTACT_MS, 30000)
        self.assertEqual(INFECTION_CHECK_INTERVAL_MS, 1000)
        self.assertEqual(INFECTION_PROB_PER_SEC, 0.05)
        self.assertEqual(
            (SIRState.SUSCEPTIBLE, SIRState.INFECTED, SIRState.RECOVERED, SIRState.VACCINATED),
            ("S", "I", "R", "V"),
        )

        sim = SIRSimulation(initial_infected=False)
        sim.current_zone = Zone.RED

        orig_random = sir_simulation.random.random
        try:
            sim.observe_peer_packet(2, SIRState.INFECTED, Zone.RED, 0)
            sir_simulation.random.random = lambda: 0.0
            self.assertIsNone(sim.check_zone_infection(0))

            sim.observe_peer_packet(2, SIRState.INFECTED, Zone.RED, 29999)
            self.assertIsNone(sim.check_zone_infection(29999))
            self.assertEqual(sim.sir_state, SIRState.SUSCEPTIBLE)

            sir_simulation.random.random = lambda: 0.99
            sim.observe_peer_packet(2, SIRState.INFECTED, Zone.RED, 30000)
            self.assertIsNone(sim.check_zone_infection(30000))
            self.assertEqual(sim.sir_state, SIRState.SUSCEPTIBLE)

            sir_simulation.random.random = lambda: 0.0
            sim.observe_peer_packet(2, SIRState.INFECTED, Zone.RED, 30500)
            self.assertIsNone(sim.check_zone_infection(30500))
            self.assertEqual(sim.sir_state, SIRState.SUSCEPTIBLE)

            sim.observe_peer_packet(2, SIRState.INFECTED, Zone.RED, 31000)
            self.assertEqual(sim.check_zone_infection(31000), 2)
            self.assertEqual(sim.sir_state, SIRState.INFECTED)
        finally:
            sir_simulation.random.random = orig_random

    def test_simulation_ends_when_no_infected_remain(self):
        # Host CentralHub detects end of simulation when all robots are non-infected
        with tempfile.TemporaryDirectory() as tmpdir:
            chub = CentralHub(output_dir=tmpdir)
            chub.handle_broadcast_packet(1, [1, 0.0, "S", "White", 1])
            self.assertFalse(chub.is_simulation_finished(now=60.0, confirm_s=5.0))

            chub.handle_broadcast_packet(2, [2, 0.0, "I", "Red", 1])
            self.assertFalse(chub.is_simulation_finished(now=100.0, confirm_s=5.0))
            chub.handle_broadcast_packet(2, [2, 5.0, "R", "Red", 2, "R"])
            self.assertEqual(chub.current_run_entries[-1].event, EventName.RECOVERY)
            self.assertFalse(chub.is_simulation_finished(now=105.0, confirm_s=5.0))
            self.assertFalse(chub.is_simulation_finished(now=109.9, confirm_s=5.0))
            self.assertTrue(chub.is_simulation_finished(now=110.0, confirm_s=5.0))

    def test_recovery_after_120_seconds(self):
        import robot.sir_simulation as sir_simulation

        self.assertEqual(RECOVERY_DURATION_MS, 120000)

        sim = SIRSimulation(initial_infected=False)
        self.assertFalse(sim.check_recovery(200000))
        self.assertEqual(sim.sir_state, SIRState.SUSCEPTIBLE)

        # Initially infected robot recovers at exactly 120000 ms
        sim_inf = SIRSimulation(initial_infected=True)
        self.assertFalse(sim_inf.check_recovery(119999))
        self.assertEqual(sim_inf.sir_state, SIRState.INFECTED)
        self.assertTrue(sim_inf.check_recovery(120000))
        self.assertEqual(sim_inf.sir_state, SIRState.RECOVERED)
        self.assertIsNone(sim_inf.infected_since_ms)
        self.assertFalse(sim_inf.check_recovery(250000))
        self.assertEqual(sim_inf.sir_state, SIRState.RECOVERED)

        # Robot infected during run recovers 120s after infection time and cannot be re-infected
        sim_dyn = SIRSimulation(initial_infected=False)
        sim_dyn.current_zone = Zone.BLUE
        orig_random = sir_simulation.random.random
        try:
            sir_simulation.random.random = lambda: 0.0
            sim_dyn.observe_peer_packet(2, SIRState.INFECTED, Zone.BLUE, 1000)
            sim_dyn.check_zone_infection(1000)
            sim_dyn.observe_peer_packet(2, SIRState.INFECTED, Zone.BLUE, 31000)
            self.assertEqual(sim_dyn.check_zone_infection(31000), 2)
            self.assertEqual(sim_dyn.sir_state, SIRState.INFECTED)
            self.assertEqual(sim_dyn.infected_since_ms, 31000)

            self.assertFalse(sim_dyn.check_recovery(31000 + RECOVERY_DURATION_MS - 1))
            self.assertEqual(sim_dyn.sir_state, SIRState.INFECTED)
            self.assertTrue(sim_dyn.check_recovery(31000 + RECOVERY_DURATION_MS))
            self.assertEqual(sim_dyn.sir_state, SIRState.RECOVERED)

            self.assertIsNone(sim_dyn.check_zone_infection(200000))
            self.assertEqual(sim_dyn.sir_state, SIRState.RECOVERED)
        finally:
            sir_simulation.random.random = orig_random

    def test_config_sync_and_validation(self):
        from copy import deepcopy
        from dataclasses import is_dataclass
        import tomllib
        from host.config_sync import DEFAULT_CONFIG_PATH, load_toml_config, sync_hub_config
        from shared.config_schema import validate_and_normalize

        cfg = load_toml_config()
        self.assertTrue(is_dataclass(cfg))
        self.assertEqual(cfg.simulation.scenario, Scenario.DEFAULT)
        self.assertEqual(cfg.simulation.infection_prob_per_sec, 0.05)
        self.assertEqual(cfg.scenarios.deadly_illness.death_delay_ms, 45000)
        self.assertEqual(cfg.scenarios.deadly_illness.death_prob_per_sec, 0.003)
        self.assertEqual(cfg.scenarios.lockdown.lockdown_start_ms, 60000)
        self.assertEqual(cfg.scenarios.re_infection.immunity_duration_ms, 60000)
        self.assertEqual(cfg.scenarios.re_infection.max_run_duration_ms, 300000)
        self.assertEqual(cfg.scenarios.vaccination.vaccination_zone, Zone.GREEN)
        self.assertEqual(cfg.host.max_run_duration_ms, 0)
        self.assertEqual(cfg.robots[2].initial_infected, True)
        self.assertEqual(cfg.default_robot.vaccinated, False)

        with DEFAULT_CONFIG_PATH.open("rb") as f:
            raw_toml = tomllib.load(f)

        # Invalid agent_type, scenario, or out-of-range parameters must fail fast
        bad_scenario = deepcopy(raw_toml)
        bad_scenario["simulation"]["scenario"] = "unknown_mode"
        with self.assertRaises(ValueError):
            validate_and_normalize(bad_scenario)

        bad_prob = deepcopy(raw_toml)
        bad_prob["simulation"]["infection_prob_per_sec"] = 1.5
        with self.assertRaises(ValueError):
            validate_and_normalize(bad_prob)

        bad_port = deepcopy(raw_toml)
        bad_port["hardware"]["left_motor_port"] = "Z"
        with self.assertRaises(ValueError):
            validate_and_normalize(bad_port)

        bad_death_delay = deepcopy(raw_toml)
        bad_death_delay["scenarios"]["deadly_illness"]["death_delay_ms"] = -1
        with self.assertRaises(ValueError):
            validate_and_normalize(bad_death_delay)

        bad_death_prob = deepcopy(raw_toml)
        bad_death_prob["scenarios"]["deadly_illness"]["death_prob_per_sec"] = -0.1
        with self.assertRaises(ValueError):
            validate_and_normalize(bad_death_prob)

        bad_lockdown_prob = deepcopy(raw_toml)
        bad_lockdown_prob["scenarios"]["lockdown"]["lockdown_infection_prob_per_sec"] = 1.5
        with self.assertRaises(ValueError):
            validate_and_normalize(bad_lockdown_prob)

        bad_immunity = deepcopy(raw_toml)
        bad_immunity["scenarios"]["re_infection"]["immunity_duration_ms"] = 0
        with self.assertRaises(ValueError):
            validate_and_normalize(bad_immunity)

        bad_vax_zone = deepcopy(raw_toml)
        bad_vax_zone["scenarios"]["vaccination"]["vaccination_zone"] = "0"
        with self.assertRaises(ValueError):
            validate_and_normalize(bad_vax_zone)

        bad_max_dur = deepcopy(raw_toml)
        bad_max_dur["host"]["max_run_duration_ms"] = -5
        with self.assertRaises(ValueError):
            validate_and_normalize(bad_max_dur)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_file = Path(tmpdir) / "generated_config.py"
            sync_hub_config(output_path=out_file)
            self.assertTrue(out_file.exists())
            namespace = {}
            exec(out_file.read_text(encoding="utf-8"), namespace)
            self.assertEqual(namespace["CONFIG"], cfg)

    def test_pybricks_module_discovery(self):
        """Verifies Pybricks ModuleFinder resolves all robot/* and shared/* imports."""
        from modulefinder import ModuleFinder
        from host.config_sync import sync_hub_config

        sync_hub_config()
        for script_name in ("run_robot.py", "run_color_sensor_logger.py"):
            finder = ModuleFinder([str(SRC_DIR)])
            finder.run_script(str(SRC_DIR / script_name))
            self.assertIn("robot.hardware", finder.modules)
            self.assertIn("shared._compat", finder.modules)
            self.assertIn("shared.enums", finder.modules)
            self.assertIn("shared.models", finder.modules)
            self.assertIn("shared.sim_config", finder.modules)
            self.assertIn("shared.config_schema", finder.modules)
            if script_name == "run_robot.py":
                self.assertIn("robot.controller", finder.modules)
                self.assertIn("robot.navigation", finder.modules)
                self.assertIn("robot.sir_simulation", finder.modules)
                self.assertIn("shared.protocol", finder.modules)

    def test_micropython_compat_shim_and_hub_runtime_constraints(self):
        """Verifies hub/shared code works under Pybricks MicroPython (no property, __dict__, or __name__)."""
        import ast
        import builtins
        from host.config_sync import sync_hub_config
        from shared._compat import _fallback_dataclass

        sync_hub_config()

        # 1. Static check: hub-executed files must not use Pybricks-disabled builtins/attributes
        hub_files = [
            SRC_DIR / "run_robot.py",
            SRC_DIR / "run_color_sensor_logger.py",
            SRC_DIR / "shared" / "_compat.py",
            SRC_DIR / "shared" / "enums.py",
            SRC_DIR / "shared" / "models.py",
            SRC_DIR / "shared" / "generated_config.py",
            SRC_DIR / "shared" / "sim_config.py",
            SRC_DIR / "shared" / "protocol.py",
            SRC_DIR / "robot" / "hardware.py",
            SRC_DIR / "robot" / "navigation.py",
            SRC_DIR / "robot" / "sir_simulation.py",
            SRC_DIR / "robot" / "controller.py",
        ]
        forbidden_builtins = {"property", "delattr", "filter", "frozenset"}
        forbidden_attrs = {"__dict__", "__name__"}

        for fpath in hub_files:
            tree = ast.parse(fpath.read_text(encoding="utf-8"), filename=str(fpath))
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id in forbidden_builtins:
                    self.fail(f"{fpath.name}:{node.lineno} uses Pybricks-disabled builtin '{node.id}'")
                if isinstance(node, ast.Attribute) and node.attr in forbidden_attrs:
                    self.fail(f"{fpath.name}:{node.lineno} accesses Pybricks-disabled '.{node.attr}'")

        # 2. Execute shared.enums -> shared.models -> shared.generated_config under simulated MicroPython
        #    where stdlib enum/dataclasses/property do not exist.
        mpy_builtins = {k: getattr(builtins, k) for k in dir(builtins) if k not in forbidden_builtins}
        orig_import = builtins.__import__

        def _mpy_import(name, globals=None, locals=None, fromlist=(), level=0):
            if name in ("enum", "dataclasses", "pathlib", "tomllib"):
                raise ImportError(f"no module named '{name}'")
            if name in fake_modules:
                return fake_modules[name]
            return orig_import(name, globals, locals, fromlist, level)

        mpy_builtins["__import__"] = _mpy_import

        class _FakeModule:
            def __init__(self, ns):
                self.__dict__.update(ns)

        fake_modules = {}
        for mod_name, rel_path in [
            ("shared._compat", SRC_DIR / "shared" / "_compat.py"),
            ("shared.enums", SRC_DIR / "shared" / "enums.py"),
            ("shared.models", SRC_DIR / "shared" / "models.py"),
            ("shared.generated_config", SRC_DIR / "shared" / "generated_config.py"),
            ("shared.sim_config", SRC_DIR / "shared" / "sim_config.py"),
            ("shared.protocol", SRC_DIR / "shared" / "protocol.py"),
        ]:
            ns = {"__builtins__": mpy_builtins, "__name__": mod_name}
            exec(compile(rel_path.read_text(encoding="utf-8"), str(rel_path), "exec"), ns)
            fake_modules[mod_name] = _FakeModule(ns)

        # Verify BLE START+scenario protocol helper under simulated MicroPython
        mpy_proto = fake_modules["shared.protocol"]
        mpy_enums = fake_modules["shared.enums"]
        start_tuple = mpy_proto.build_start_command(mpy_enums.Scenario.LOCKDOWN)
        self.assertEqual(start_tuple, (1, 2))
        self.assertEqual(
            mpy_proto.parse_control_command(start_tuple),
            (mpy_enums.ControlCommand.START, mpy_enums.Scenario.LOCKDOWN),
        )
        self.assertEqual(
            mpy_proto.parse_control_command(mpy_enums.ControlCommand.START),
            (mpy_enums.ControlCommand.START, None),
        )

        cfg = fake_modules["shared.generated_config"].CONFIG
        self.assertEqual(cfg.robot_for(2).initial_infected, True)
        self.assertEqual(cfg.robot_for(2).agent_type, "A")
        self.assertEqual(cfg.robot_for(2).vaccinated_label(), "No")
        self.assertEqual(cfg.robot_for(1).initial_infected, False)
        self.assertEqual(cfg.robot_for(5).agent_type, "B")
        self.assertIn("initial_infected=True", repr(cfg.robot_for(2)))

        # Verify _fallback_dataclass directly on PeerStatus and TelemetryEntry
        entry = fake_modules["shared.models"].TelemetryEntry(robot_id=2, sir_state="I", zone="Red")
        self.assertEqual(entry.to_dict()["SIR_State"], "I")
        peer = fake_modules["shared.models"].PeerStatus(state="I", zone="Red", last_seen_ms=1000)
        self.assertIsNone(peer.contact_start_ms)
        self.assertEqual(peer.state, "I")
        self.assertIsNotNone(_fallback_dataclass)

    def test_channel_zero_broadcaster_reports_winrt_status_errors(self):
        """Broadcaster prints diagnostics and returns False on RESOURCE_IN_USE without raising."""
        import asyncio
        import io
        from contextlib import redirect_stdout
        from enum import Enum
        from types import SimpleNamespace
        from unittest.mock import patch

        from host.ble_broadcaster import ChannelZeroBroadcaster

        class FakeStatus(Enum):
            WAITING = 1
            STARTED = 2

        class FakeError(Enum):
            SUCCESS = 0
            RESOURCE_IN_USE = 2

        class FakePublisher:
            def __init__(self, final_status, events):
                self.status = final_status
                self._events = events
                self._callbacks = {}
                self.stopped = False

            def add_status_changed(self, cb):
                token = object()
                self._callbacks[token] = cb
                return token

            def remove_status_changed(self, token):
                self._callbacks.pop(token, None)

            def start(self):
                for st, err in self._events:
                    args = SimpleNamespace(status=st, error=err)
                    for cb in list(self._callbacks.values()):
                        cb(self, args)

            def stop(self):
                self.stopped = True

        # 1. Failing publisher (WAITING + RESOURCE_IN_USE) prints error and returns False
        fail_pub = FakePublisher(
            FakeStatus.WAITING,
            [(FakeStatus.WAITING, FakeError.SUCCESS), (FakeStatus.WAITING, FakeError.RESOURCE_IN_USE)],
        )
        buf = io.StringIO()
        with patch("host.ble_broadcaster.WINDOWS_PLATFORM", sys.platform), patch(
            "host.ble_broadcaster.FORCE_ANDROID_BRIDGE", False
        ), patch(
            "host.ble_broadcaster._create_winrt_publisher", return_value=fail_pub
        ), redirect_stdout(buf):
            ok = asyncio.run(ChannelZeroBroadcaster().broadcast_command(ControlCommand.START, duration_s=0.0))
        self.assertFalse(ok)
        self.assertTrue(fail_pub.stopped)
        output = buf.getvalue()
        self.assertIn("RESOURCE_IN_USE", output)
        self.assertIn("00006101", output)

        # 2. Healthy publisher (STARTED + SUCCESS) returns True with no error printed
        ok_pub = FakePublisher(
            FakeStatus.STARTED,
            [(FakeStatus.WAITING, FakeError.SUCCESS), (FakeStatus.STARTED, FakeError.SUCCESS)],
        )
        buf_ok = io.StringIO()
        with patch("host.ble_broadcaster.WINDOWS_PLATFORM", sys.platform), patch(
            "host.ble_broadcaster.FORCE_ANDROID_BRIDGE", False
        ), patch(
            "host.ble_broadcaster._create_winrt_publisher", return_value=ok_pub
        ), redirect_stdout(buf_ok):
            ok = asyncio.run(ChannelZeroBroadcaster().broadcast_command(ControlCommand.START, duration_s=0.0))
        self.assertTrue(ok)
        self.assertTrue(ok_pub.stopped)
        self.assertEqual(buf_ok.getvalue(), "")

    def test_central_hub_stop_retries_until_silent_and_records_contact_id(self):
        """CentralHub retries STOP when a robot keeps broadcasting, and parses Contact_ID."""
        import asyncio
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmpdir:
            chub = CentralHub(output_dir=tmpdir)
            chub.handle_broadcast_packet(1, [1, 10.0, "I", "Blue", 2, "I", 2])
            self.assertEqual(chub.current_run_entries[-1].contact_id, 2)
            self.assertEqual(chub.current_run_entries[-1].event, EventName.INFECTION)

            calls = []

            async def fake_broadcast(cmd, duration_s=0.0):
                calls.append(cmd)
                return True

            orig_sleep = asyncio.sleep

            async def fake_sleep(_delay):
                # On the first STOP attempt, Robot 7 is still broadcasting during flush
                if len(calls) == 1:
                    chub.handle_broadcast_packet(7, [7, 15.0, "R", "Blue", 3, "S"])
                await orig_sleep(0)

            chub.broadcaster.broadcast_command = fake_broadcast
            with patch("host.central_hub.asyncio.sleep", side_effect=fake_sleep):
                asyncio.run(chub.stop_all(max_attempts=3))

            # Attempt 1 saw Robot 7 still broadcasting -> retried on Attempt 2 -> all silent
            self.assertEqual(calls, [ControlCommand.STOP, ControlCommand.STOP])
            self.assertFalse(chub.run_started)

    def test_default_scenario_isolates_other_scenario_behaviors(self):
        """Default SIR scenario must not trigger mortality, lockdown, waning immunity, or vaccination."""
        import robot.sir_simulation as sir_simulation
        from shared.sim_config import (
            DEATH_CHECK_INTERVAL_MS,
            IMMUNITY_DURATION_MS,
            LOCKDOWN_START_MS,
            VACCINATION_DWELL_MS,
            VACCINATION_START_MS,
            VACCINATION_ZONE,
            effective_max_run_duration_ms,
        )

        self.assertEqual(effective_max_run_duration_ms(Scenario.DEFAULT), 0)
        self.assertEqual(effective_max_run_duration_ms(Scenario.RE_INFECTION), 300000)

        orig_random = sir_simulation.random.random
        try:
            sir_simulation.random.random = lambda: 0.0

            # initial_vaccinated is ignored outside vaccination scenario
            s_sim = SIRSimulation(initial_vaccinated=True, scenario=Scenario.DEFAULT)
            self.assertEqual(s_sim.sir_state, SIRState.SUSCEPTIBLE)

            # Lockdown never activates
            self.assertFalse(s_sim.is_lockdown_active(LOCKDOWN_START_MS + 10000))
            self.assertEqual(s_sim.current_infection_prob(LOCKDOWN_START_MS + 10000), INFECTION_PROB_PER_SEC)

            # Vaccination never activates
            s_sim.current_zone = VACCINATION_ZONE
            self.assertFalse(s_sim.check_vaccination(VACCINATION_START_MS))
            self.assertFalse(s_sim.check_vaccination(VACCINATION_START_MS + VACCINATION_DWELL_MS))
            self.assertEqual(s_sim.sir_state, SIRState.SUSCEPTIBLE)

            # Mortality never activates, and immunity never wanes
            i_sim = SIRSimulation(initial_infected=True, scenario=Scenario.DEFAULT)
            self.assertFalse(i_sim.check_death(DEATH_CHECK_INTERVAL_MS))
            self.assertEqual(i_sim.sir_state, SIRState.INFECTED)
            self.assertTrue(i_sim.check_recovery(RECOVERY_DURATION_MS))
            self.assertFalse(i_sim.check_immunity_loss(RECOVERY_DURATION_MS + IMMUNITY_DURATION_MS + 10000))
            self.assertEqual(i_sim.sir_state, SIRState.RECOVERED)
        finally:
            sir_simulation.random.random = orig_random

    def test_deadly_illness_scenario(self):
        import robot.sir_simulation as sir_simulation
        from shared.sim_config import DEATH_CHECK_INTERVAL_MS, DEATH_DELAY_MS, DEATH_PROB_PER_SEC

        self.assertEqual(DEATH_DELAY_MS, 45000)
        self.assertEqual(DEATH_CHECK_INTERVAL_MS, 1000)
        self.assertEqual(DEATH_PROB_PER_SEC, 0.003)
        self.assertEqual(SIRState.DEAD, "D")
        self.assertIsNotNone(ICON_D)

        orig_random = sir_simulation.random.random
        try:
            sir_simulation.random.random = lambda: 0.0

            s_sim = SIRSimulation(initial_infected=False, scenario=Scenario.DEADLY_ILLNESS)
            self.assertFalse(s_sim.check_death(10000))
            self.assertEqual(s_sim.sir_state, SIRState.SUSCEPTIBLE)

            i_sim = SIRSimulation(initial_infected=True, scenario=Scenario.DEADLY_ILLNESS)
            # No death rolls before DEATH_DELAY_MS elapses
            self.assertFalse(i_sim.check_death(DEATH_DELAY_MS - 1))
            # Reaching DEATH_DELAY_MS arms the roll timer without rolling immediately
            self.assertFalse(i_sim.check_death(DEATH_DELAY_MS))
            self.assertFalse(i_sim.check_death(DEATH_DELAY_MS + DEATH_CHECK_INTERVAL_MS - 1))

            sir_simulation.random.random = lambda: 0.99
            self.assertFalse(i_sim.check_death(DEATH_DELAY_MS + DEATH_CHECK_INTERVAL_MS))
            self.assertEqual(i_sim.sir_state, SIRState.INFECTED)

            sir_simulation.random.random = lambda: 0.0
            self.assertTrue(i_sim.check_death(DEATH_DELAY_MS + 2 * DEATH_CHECK_INTERVAL_MS))
            self.assertEqual(i_sim.sir_state, SIRState.DEAD)
            self.assertIsNone(i_sim.infected_since_ms)

            # Dead robot cannot recover or infect others
            self.assertFalse(i_sim.check_recovery(RECOVERY_DURATION_MS + 10000))
            s_sim.current_zone = Zone.RED
            s_sim.observe_peer_packet(2, SIRState.DEAD, Zone.RED, 10000)
            s_sim.observe_peer_packet(2, SIRState.DEAD, Zone.RED, 50000)
            self.assertIsNone(s_sim.check_zone_infection(50000))
            self.assertEqual(s_sim.sir_state, SIRState.SUSCEPTIBLE)
        finally:
            sir_simulation.random.random = orig_random

    def test_lockdown_scenario(self):
        import robot.sir_simulation as sir_simulation
        from shared.sim_config import LOCKDOWN_INFECTION_PROB_PER_SEC, LOCKDOWN_START_MS

        self.assertEqual(LOCKDOWN_START_MS, 60000)
        self.assertEqual(LOCKDOWN_INFECTION_PROB_PER_SEC, 0.01)
        mid_roll = (LOCKDOWN_INFECTION_PROB_PER_SEC + INFECTION_PROB_PER_SEC) / 2.0

        orig_random = sir_simulation.random.random
        try:
            sim_before = SIRSimulation(initial_infected=False, scenario=Scenario.LOCKDOWN)
            sim_before.current_zone = Zone.RED
            self.assertFalse(sim_before.is_lockdown_active(LOCKDOWN_START_MS - 1))
            self.assertEqual(sim_before.current_infection_prob(LOCKDOWN_START_MS - 1), INFECTION_PROB_PER_SEC)

            sir_simulation.random.random = lambda: mid_roll
            sim_before.observe_peer_packet(2, SIRState.INFECTED, Zone.RED, 0)
            self.assertIsNone(sim_before.check_zone_infection(0))
            sim_before.observe_peer_packet(2, SIRState.INFECTED, Zone.RED, INFECTION_CONTACT_MS)
            self.assertEqual(sim_before.check_zone_infection(INFECTION_CONTACT_MS), 2)

            sim_after = SIRSimulation(initial_infected=False, scenario=Scenario.LOCKDOWN)
            sim_after.current_zone = Zone.RED
            self.assertTrue(sim_after.is_lockdown_active(LOCKDOWN_START_MS))
            self.assertEqual(sim_after.current_infection_prob(LOCKDOWN_START_MS), LOCKDOWN_INFECTION_PROB_PER_SEC)

            t0 = LOCKDOWN_START_MS
            sim_after.observe_peer_packet(2, SIRState.INFECTED, Zone.RED, t0)
            self.assertIsNone(sim_after.check_zone_infection(t0))

            t_roll_1 = t0 + INFECTION_CONTACT_MS
            sim_after.observe_peer_packet(2, SIRState.INFECTED, Zone.RED, t_roll_1)
            self.assertIsNone(sim_after.check_zone_infection(t_roll_1))
            self.assertEqual(sim_after.sir_state, SIRState.SUSCEPTIBLE)

            sir_simulation.random.random = lambda: LOCKDOWN_INFECTION_PROB_PER_SEC / 2.0
            t_roll_2 = t_roll_1 + INFECTION_CHECK_INTERVAL_MS
            sim_after.observe_peer_packet(2, SIRState.INFECTED, Zone.RED, t_roll_2)
            self.assertEqual(sim_after.check_zone_infection(t_roll_2), 2)
            self.assertEqual(sim_after.sir_state, SIRState.INFECTED)
        finally:
            sir_simulation.random.random = orig_random

    def test_re_infection_scenario_and_max_run_duration(self):
        import robot.sir_simulation as sir_simulation
        from shared.sim_config import IMMUNITY_DURATION_MS

        self.assertEqual(IMMUNITY_DURATION_MS, 60000)

        sim = SIRSimulation(initial_infected=True, scenario=Scenario.RE_INFECTION)
        sim.current_zone = Zone.RED

        self.assertTrue(sim.check_recovery(RECOVERY_DURATION_MS))
        self.assertEqual(sim.sir_state, SIRState.RECOVERED)
        self.assertFalse(sim.check_immunity_loss(RECOVERY_DURATION_MS + IMMUNITY_DURATION_MS - 1))

        t_wane = RECOVERY_DURATION_MS + IMMUNITY_DURATION_MS
        self.assertTrue(sim.check_immunity_loss(t_wane))
        self.assertEqual(sim.sir_state, SIRState.SUSCEPTIBLE)

        orig_random = sir_simulation.random.random
        try:
            sir_simulation.random.random = lambda: 0.0
            sim.observe_peer_packet(3, SIRState.INFECTED, Zone.RED, t_wane)
            self.assertIsNone(sim.check_zone_infection(t_wane))
            t_reinf = t_wane + INFECTION_CONTACT_MS
            sim.observe_peer_packet(3, SIRState.INFECTED, Zone.RED, t_reinf)
            self.assertEqual(sim.check_zone_infection(t_reinf), 3)
            self.assertEqual(sim.sir_state, SIRState.INFECTED)
        finally:
            sir_simulation.random.random = orig_random

        with tempfile.TemporaryDirectory() as tmpdir:
            chub = CentralHub(max_duration_s=300.0, output_dir=tmpdir, scenario=Scenario.RE_INFECTION)
            self.assertFalse(chub.is_max_duration_reached(now=1000.0))
            chub.handle_broadcast_packet(2, [2, 10.0, "I", "Red", 1, "A"])
            chub.run_started_at = 1000.0
            self.assertFalse(chub.is_max_duration_reached(now=1299.9))
            self.assertTrue(chub.is_max_duration_reached(now=1300.0))

            chub.run_started_at = 2000.0
            chub.handle_broadcast_packet(2, [2, 300.0, "I", "Red", 2, "S"])
            self.assertTrue(chub.is_max_duration_reached(now=2001.0))
            self.assertFalse(chub.is_max_duration_reached(now=9999.0, max_duration_s=0.0))

    def test_vaccination_scenario(self):
        import robot.sir_simulation as sir_simulation
        from shared.sim_config import VACCINATION_DWELL_MS, VACCINATION_START_MS, VACCINATION_ZONE

        orig_random = sir_simulation.random.random
        try:
            sir_simulation.random.random = lambda: 0.0

            # Pre-vaccinated robot starts in V
            pre_vax = SIRSimulation(initial_vaccinated=True, scenario=Scenario.VACCINATION)
            self.assertEqual(pre_vax.sir_state, SIRState.VACCINATED)

            sim = SIRSimulation(initial_infected=False, scenario=Scenario.VACCINATION)
            sim.current_zone = VACCINATION_ZONE
            # Before vaccination_start_ms, no vaccination
            self.assertFalse(sim.check_vaccination(VACCINATION_START_MS - 1))
            self.assertIsNone(sim.vaccination_zone_enter_ms)

            # Dwell in vaccination zone then roll
            self.assertFalse(sim.check_vaccination(VACCINATION_START_MS))
            self.assertFalse(sim.check_vaccination(VACCINATION_START_MS + VACCINATION_DWELL_MS - 1))
            self.assertTrue(sim.check_vaccination(VACCINATION_START_MS + VACCINATION_DWELL_MS))
            self.assertEqual(sim.sir_state, SIRState.VACCINATED)

            # Vaccinated robot is immune to infection
            sim.observe_peer_packet(2, SIRState.INFECTED, VACCINATION_ZONE, 100000)
            sim.observe_peer_packet(2, SIRState.INFECTED, VACCINATION_ZONE, 150000)
            self.assertIsNone(sim.check_zone_infection(150000))
            self.assertEqual(sim.sir_state, SIRState.VACCINATED)

            # Infected robot blocked by default, allowed when toggle is True
            i_blocked = SIRSimulation(
                initial_infected=True, allow_infected_vaccination=False, scenario=Scenario.VACCINATION
            )
            i_blocked.current_zone = VACCINATION_ZONE
            self.assertFalse(i_blocked.check_vaccination(VACCINATION_START_MS))
            self.assertFalse(i_blocked.check_vaccination(VACCINATION_START_MS + VACCINATION_DWELL_MS))
            self.assertEqual(i_blocked.sir_state, SIRState.INFECTED)

            i_allowed = SIRSimulation(
                initial_infected=True, allow_infected_vaccination=True, scenario=Scenario.VACCINATION
            )
            i_allowed.current_zone = VACCINATION_ZONE
            self.assertFalse(i_allowed.check_vaccination(VACCINATION_START_MS))
            self.assertTrue(i_allowed.check_vaccination(VACCINATION_START_MS + VACCINATION_DWELL_MS))
            self.assertEqual(i_allowed.sir_state, SIRState.VACCINATED)
        finally:
            sir_simulation.random.random = orig_random

    def test_central_hub_banner_and_plot_analysis_for_all_scenarios(self):
        import io
        from contextlib import redirect_stdout
        from host.central_hub import print_help

        buf = io.StringIO()
        with redirect_stdout(buf):
            print_help(scenario=Scenario.LOCKDOWN, max_duration_s=0.0)
        banner = buf.getvalue()
        self.assertIn("Active Scenario", banner)
        self.assertIn("lockdown", banner)

        with tempfile.TemporaryDirectory() as tmpdir:
            chub = CentralHub(output_dir=tmpdir)
            chub.handle_broadcast_packet(1, [1, 0.0, "S", "Green", 1, "A"])
            chub.handle_broadcast_packet(2, [2, 0.0, "I", "Red", 1, "A"])
            chub.handle_broadcast_packet(1, [1, 92.0, "V", "Green", 2, "V"])
            chub.handle_broadcast_packet(2, [2, 110.0, "D", "Red", 2, "D"])

            self.assertEqual(chub.current_run_entries[2].event, EventName.VACCINATION)
            self.assertEqual(chub.current_run_entries[2].vaccinated, VaccinatedStatus.YES)
            self.assertEqual(chub.current_run_entries[3].event, EventName.DEATH)
            self.assertEqual(chub.current_run_entries[3].sir_state, SIRState.DEAD)

            saved = chub.save_run()
            self.assertIsNotNone(saved)
            assert saved is not None

            orig_mpl = {k: sys.modules.get(k) for k in ("matplotlib", "matplotlib.patches", "matplotlib.pyplot")}
            try:
                for k in orig_mpl:
                    if orig_mpl[k] is None:
                        sys.modules[k] = MagicMock()
                from host.plot_runs import _resolve_marker_times, analyze_run

                analysis = analyze_run(saved)
                self.assertEqual(len(analysis.vaccination_events), 1)
                self.assertEqual(analysis.vaccinations_by_zone["Green"], 1)
                self.assertEqual(analysis.robots[1].vaccination_t, 92.0)
                self.assertEqual(analysis.robots[1].vaccinated, "Yes")
                self.assertEqual(len(analysis.death_events), 1)
                self.assertEqual(analysis.deaths_by_zone["Red"], 1)
                self.assertEqual(analysis.robots[2].death_t, 110.0)
                self.assertEqual(analysis.sir_timeline[-1][4], 1)
                self.assertEqual(analysis.sir_timeline[-1][5], 1)
                self.assertEqual(analysis.inferred_transitions, [])

                # Explicit default scenario should suppress optional lockdown/vax marker lines
                self.assertEqual(_resolve_marker_times(analysis, scenario="default"), (None, None))
            finally:
                for k, v in orig_mpl.items():
                    if v is None:
                        sys.modules.pop(k, None)

    def test_ble_start_command_carries_scenario_and_switches_robot_without_redeploy(self):
        """Host broadcasts (START, scenario_code) over BLE Ch 0 and robots apply it on reset_run."""
        import asyncio
        from shared.enums import ScenarioCode
        from shared.protocol import (
            SCENARIO_CODE_TO_NAME,
            SCENARIO_NAME_TO_CODE,
            build_start_command,
            parse_control_command,
            scenario_code_from_name,
            scenario_name_from_code,
        )

        # 1. Complete bijection between Scenario and ScenarioCode + BLE round-trip
        self.assertEqual(set(SCENARIO_NAME_TO_CODE.keys()), set(Scenario))
        self.assertEqual(set(SCENARIO_CODE_TO_NAME.keys()), set(ScenarioCode))

        for sc in Scenario:
            payload_tuple = build_start_command(sc)
            self.assertEqual(payload_tuple, (int(ControlCommand.START), int(scenario_code_from_name(sc))))
            raw = encode_pybricks_payload(0, payload_tuple)
            self.assertEqual(len(raw), 5)  # 1 ch byte + 2x (1 header + 1 int8)
            ch, vals = decode_pybricks_payload(raw)
            self.assertEqual(ch, 0)
            self.assertEqual(parse_control_command(tuple(vals)), (ControlCommand.START, sc))
            self.assertEqual(scenario_name_from_code(str(sc)), sc)

        # 2. Backwards compatibility & edge cases for parse_control_command
        self.assertEqual(parse_control_command(ControlCommand.START), (ControlCommand.START, None))
        self.assertEqual(parse_control_command("START"), (ControlCommand.START, None))
        self.assertEqual(parse_control_command((ControlCommand.START,)), (ControlCommand.START, None))
        self.assertEqual(parse_control_command((ControlCommand.START, 99)), (ControlCommand.START, None))
        self.assertEqual(parse_control_command(("START", "lockdown")), (ControlCommand.START, Scenario.LOCKDOWN))
        self.assertEqual(parse_control_command(ControlCommand.STOP), (ControlCommand.STOP, None))
        self.assertEqual(parse_control_command("STOP"), (ControlCommand.STOP, None))
        self.assertEqual(parse_control_command((ControlCommand.STOP, 1)), (ControlCommand.STOP, None))
        for invalid in (None, True, False, (), (True, 1), (False, 0), "UNKNOWN"):
            self.assertEqual(parse_control_command(invalid), (None, None))

        # 3. Robot simulation applies received scenario on reset_run (including initial_vaccinated)
        sim = SIRSimulation(initial_infected=False, initial_vaccinated=True, scenario=Scenario.DEFAULT)
        self.assertEqual(sim.sir_state, SIRState.SUSCEPTIBLE)

        sim.reset_run(scenario=Scenario.VACCINATION)
        self.assertEqual(sim.scenario, Scenario.VACCINATION)
        self.assertEqual(sim.sir_state, SIRState.VACCINATED)

        sim.reset_run(scenario=Scenario.LOCKDOWN)
        self.assertEqual(sim.scenario, Scenario.LOCKDOWN)
        self.assertEqual(sim.sir_state, SIRState.SUSCEPTIBLE)
        self.assertTrue(sim.is_lockdown_active(60000))

        # Bare START (scenario=None) keeps current scenario
        sim.reset_run(scenario=None)
        self.assertEqual(sim.scenario, Scenario.LOCKDOWN)

        # 4. CentralHub broadcasts (START, scenario_code) and supports switching scenarios live
        with tempfile.TemporaryDirectory() as tmpdir:
            chub = CentralHub(output_dir=tmpdir, scenario=Scenario.DEFAULT)
            self.assertEqual(chub.max_duration_s, 0.0)

            chub.set_scenario("re_infection")
            self.assertEqual(chub.scenario, Scenario.RE_INFECTION)
            self.assertEqual(chub.max_duration_s, 300.0)

            chub.set_scenario("lockdown")
            self.assertEqual(chub.scenario, Scenario.LOCKDOWN)
            self.assertEqual(chub.max_duration_s, 0.0)

            with self.assertRaises(ValueError):
                chub.set_scenario("nonexistent_scenario")

            sent = []

            async def fake_broadcast(cmd, duration_s=0.0):
                sent.append(cmd)
                return True

            chub.broadcaster.broadcast_command = fake_broadcast
            asyncio.run(chub.start_all())
            self.assertEqual(sent, [(int(ControlCommand.START), int(ScenarioCode.LOCKDOWN))])


if __name__ == "__main__":
    unittest.main()
