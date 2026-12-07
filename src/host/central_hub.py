"""
Central Hub: 100% Connectionless BLE Broadcast Controller & Telemetry Receiver.

Architecture (No BLE GATT Connections):
- Outgoing (Channel 0):
  Uses Windows WinRT BluetoothLEAdvertisementPublisher to broadcast START (1)
  and STOP (2) commands on Pybricks BLE Channel 0 (Manufacturer ID 0x0397).
  All robots observe ONLY Channel 0.
- Incoming (Channels 1..10):
  Uses BleakScanner to passively observe telemetry broadcasts emitted by
  Robots 1..10 on Channels 1..10.
- Auto-Save:
  Saves each run to logs/run_XX_YYYYMMDD_HHMMSS.json when stopped, when all
  infected robots have recovered, or after inactivity timeout.
"""

import asyncio
from dataclasses import dataclass
from datetime import datetime
import json
from pathlib import Path
import sys
import time

from bleak import BleakScanner

from host.ble_broadcaster import ChannelZeroBroadcaster, DEFAULT_BROADCAST_DURATION_S
from host.ble_codec import decode_pybricks_payload
from shared.enums import ControlCommand, EventCode, EventName, SIRState, Scenario, VaccinatedStatus
from shared.models import NO_CONTACT_ID, TelemetryEntry
from shared.protocol import (
    CONTROL_CHANNEL,
    LEGO_COMPANY_ID,
    ROBOT_CHANNELS,
    STANDBY_TAG,
    build_start_command,
    build_telemetry_entry,
    event_name_from_code,
    scenario_code_from_name,
    scenario_name_from_code,
)
from shared.sim_config import (
    ACTIVE_SCENARIO,
    EFFECTIVE_MAX_RUN_DURATION_MS,
    HOST_CONFIG,
    MAX_ROBOTS,
    effective_max_run_duration_ms,
    get_robot_stats,
)

INACTIVITY_TIMEOUT_SECONDS = HOST_CONFIG.inactivity_timeout_ms / 1000.0
NO_INFECTED_END_SECONDS = HOST_CONFIG.no_infected_end_ms / 1000.0
MAX_RUN_DURATION_SECONDS = EFFECTIVE_MAX_RUN_DURATION_MS / 1000.0
POLL_INTERVAL_SECONDS = HOST_CONFIG.poll_interval_ms / 1000.0
POST_STOP_FLUSH_SECONDS = HOST_CONFIG.post_stop_flush_ms / 1000.0
PROJECT_ROOT = Path(__file__).resolve().parents[2]
OUTPUT_DIR = PROJECT_ROOT / HOST_CONFIG.logs_dir

TIMESTAMP_FILE_FMT = "%Y%m%d_%H%M%S"
TIMESTAMP_LOG_FMT = "%H:%M:%S"
DIVIDER_LINE = "=" * 60
STOP_MAX_ATTEMPTS = 3

START_COMMANDS = ("s", "start", "")
STOP_COMMANDS = ("x", "stop", "q")
STATUS_COMMANDS = ("status", "list")
SCENARIO_COMMANDS = ("scenario", "sc")
SAVE_COMMANDS = ("save",)
HELP_COMMANDS = ("h", "help")
EXIT_COMMANDS = ("exit", "quit")


@dataclass
class StandbyRobot:
    """Tracks a robot detected in Standby mode before a run starts."""

    robot_id: int
    channel: int
    sir_state: str
    last_seen: float


class CentralHub:
    """Coordinates connectionless BLE broadcast runs and records robot telemetry."""

    def __init__(
        self,
        timeout_s: float = INACTIVITY_TIMEOUT_SECONDS,
        max_duration_s: float | None = None,
        output_dir: str | Path = OUTPUT_DIR,
        observe_channels=ROBOT_CHANNELS,
        scenario: Scenario = ACTIVE_SCENARIO,
    ):
        self.timeout_s = timeout_s
        self.scenario = scenario
        self.max_duration_s = (
            effective_max_run_duration_ms(scenario) / 1000.0
            if max_duration_s is None
            else max_duration_s
        )
        self.output_dir = Path(output_dir)
        self.observe_channels = set(observe_channels)
        self.broadcaster = ChannelZeroBroadcaster(CONTROL_CHANNEL)

        self.standby_robots: dict[int, StandbyRobot] = {}
        self.current_run_entries: list[TelemetryEntry] = []
        self.seen_signatures: set[tuple] = set()
        self.robot_states: dict[int, str] = {}
        self._last_rx_by_robot: dict[int, float] = {}
        self.ever_saw_infected = False
        self.no_infected_since: float | None = None
        self.last_packet_time: float | None = None
        self.run_started_at: float | None = None
        self.max_robot_timestamp_s: float = 0.0
        self.run_started = False
        self.run_number = 1
        self._running = True
        self._stopping = False
        self._control_lock = asyncio.Lock()

    def _reset_run_state(self) -> None:
        self.current_run_entries = []
        self.seen_signatures.clear()
        self.standby_robots.clear()
        self.robot_states.clear()
        self._last_rx_by_robot.clear()
        self.ever_saw_infected = False
        self.no_infected_since = None
        self.last_packet_time = None
        self.run_started_at = None
        self.max_robot_timestamp_s = 0.0
        self.run_started = False

    def is_max_duration_reached(
        self, now: float | None = None, max_duration_s: float | None = None
    ) -> bool:
        """
        Returns True once the active run has reached `max_duration_s` seconds
        (by host wall-clock elapsed time or observed robot timestamp).
        Disabled when `max_duration_s <= 0`.
        """
        limit_s = self.max_duration_s if max_duration_s is None else max_duration_s
        if not self.run_started or limit_s <= 0:
            return False
        if self.max_robot_timestamp_s >= limit_s:
            return True
        if self.run_started_at is None:
            return False
        current_time = time.time() if now is None else now
        return (current_time - self.run_started_at) >= limit_s

    def is_simulation_finished(
        self, now: float | None = None, confirm_s: float = NO_INFECTED_END_SECONDS
    ) -> bool:
        """
        Returns True once at least one robot was infected in the current run
        and no tracked robot remains infected for `confirm_s` seconds.
        """
        if not self.run_started or not self.ever_saw_infected:
            self.no_infected_since = None
            return False
        if any(state == SIRState.INFECTED for state in self.robot_states.values()):
            self.no_infected_since = None
            return False

        current_time = time.time() if now is None else now
        if self.no_infected_since is None:
            self.no_infected_since = current_time
            return False
        return (current_time - self.no_infected_since) >= confirm_s

    def record_entry(self, entry: TelemetryEntry, seq_num: int | None = None) -> None:
        """Deduplicates and stores a telemetry event from Channels 1..10."""
        sig = (
            (entry.robot_id, seq_num)
            if seq_num is not None
            else (entry.robot_id, entry.time_stamp, entry.event)
        )
        if sig in self.seen_signatures:
            return

        self.seen_signatures.add(sig)
        self.current_run_entries.append(entry)
        self.robot_states[entry.robot_id] = entry.sir_state
        if entry.sir_state == SIRState.INFECTED:
            self.ever_saw_infected = True
            self.no_infected_since = None
        self.last_packet_time = time.time()
        if self.run_started_at is None:
            self.run_started_at = self.last_packet_time
        if entry.time_stamp > self.max_robot_timestamp_s:
            self.max_robot_timestamp_s = entry.time_stamp
        self.run_started = True

        time_str = datetime.now().strftime(TIMESTAMP_LOG_FMT)
        event_str = f" | Event: {entry.event}" if entry.event != EventName.SAMPLE else ""
        print(
            f"[{time_str}] 📡 Ch {entry.robot_id:2d} | Robot {entry.robot_id} | "
            f"t={entry.time_stamp:5.1f}s | State: {entry.sir_state:1} | "
            f"Zone: {entry.zone} | Type: {entry.agent_type}{event_str}"
        )

    def _handle_standby_packet(self, channel: int, values: list) -> None:
        rid = int(values[1]) if len(values) >= 2 else channel
        state = str(values[2]) if len(values) >= 3 else SIRState.UNKNOWN
        is_new = rid not in self.standby_robots
        self.standby_robots[rid] = StandbyRobot(
            robot_id=rid,
            channel=channel,
            sir_state=state,
            last_seen=time.time(),
        )
        if is_new:
            time_str = datetime.now().strftime(TIMESTAMP_LOG_FMT)
            print(
                f"[{time_str}] 🟠 Robot {rid} (Channel {channel}) READY in Standby | SIR State: {state}"
            )

    def handle_broadcast_packet(self, channel: int, values: list) -> None:
        """
        Processes connectionless BLE broadcast advertisements.
        Strictly listens ONLY to `self.observe_channels` (ignores Channel 0).
        """
        if channel not in self.observe_channels or not values:
            return

        if values[0] == STANDBY_TAG:
            self._handle_standby_packet(channel, values)
            return

        # Telemetry tuple: (robot_id, elapsed_s, sir_state, zone[, seq_num[, event_code[, contact_id]]])
        if (
            len(values) >= 4
            and isinstance(values[0], int)
            and not isinstance(values[0], bool)
        ):
            robot_id = int(values[0])
            self._last_rx_by_robot[robot_id] = time.time()
            elapsed_s = float(values[1])
            sir_state = str(values[2])
            zone = str(values[3])
            seq_num = int(values[4]) if len(values) >= 5 else None
            event_code = str(values[5]) if len(values) >= 6 else EventCode.SAMPLE
            event_name = event_name_from_code(event_code)
            contact_id: object = (
                int(values[6])
                if len(values) >= 7 and isinstance(values[6], int) and not isinstance(values[6], bool)
                else NO_CONTACT_ID
            )

            stats = get_robot_stats(robot_id)
            vaccinated_label = (
                VaccinatedStatus.YES
                if sir_state == SIRState.VACCINATED or event_name == EventName.VACCINATION
                else stats.vaccinated_label()
            )
            entry = build_telemetry_entry(
                timestamp_s=elapsed_s,
                robot_id=robot_id,
                event_name=event_name,
                zone=zone,
                sir_state=sir_state,
                agent_type=stats.agent_type,
                vaccinated=vaccinated_label,
                contact_id=contact_id,
            )
            self.record_entry(entry, seq_num=seq_num)

    def set_scenario(self, scenario_name: str | Scenario) -> Scenario:
        """
        Switches the active scenario for subsequent runs and refreshes `max_duration_s`.
        Raises ValueError if `scenario_name` is not a valid `Scenario`.
        """
        resolved = scenario_name_from_code(str(scenario_name).strip().lower())
        if resolved is None:
            valid = ", ".join(str(s) for s in Scenario)
            raise ValueError(f"Unknown scenario {scenario_name!r}. Valid options: {valid}")
        self.scenario = resolved
        self.max_duration_s = effective_max_run_duration_ms(resolved) / 1000.0
        return resolved

    async def start_all(self) -> None:
        """Broadcasts START + scenario code on BLE Channel 0 to all robots."""
        async with self._control_lock:
            start_payload = build_start_command(self.scenario)
            print(f"\n{DIVIDER_LINE}")
            print(
                f"🚀 BROADCASTING 'START' ON BLE CHANNEL {CONTROL_CHANNEL} TO ALL ROBOTS "
                f"(scenario: {self.scenario}, code: {start_payload[1]})..."
            )
            print(DIVIDER_LINE)

            self.robot_states.clear()
            self._last_rx_by_robot.clear()
            self.ever_saw_infected = False
            self.no_infected_since = None
            self.run_started = True
            now_s = time.time()
            self.run_started_at = now_s
            self.max_robot_timestamp_s = 0.0
            self.last_packet_time = now_s

            ok = await self.broadcaster.broadcast_command(
                start_payload, duration_s=DEFAULT_BROADCAST_DURATION_S
            )
            if ok:
                print(
                    f"✅ START broadcast finished! Run #{self.run_number} is now live "
                    f"(listening on Ch 1..{max(self.observe_channels)}).\n"
                )

    async def stop_all(self, max_attempts: int = STOP_MAX_ATTEMPTS) -> None:
        """Broadcasts STOP on BLE Channel 0, retrying if any robots are still active."""
        async with self._control_lock:
            self._stopping = True
            try:
                print(f"\n{DIVIDER_LINE}")
                print(f"🛑 BROADCASTING 'STOP' ON BLE CHANNEL {CONTROL_CHANNEL} TO ALL ROBOTS...")
                print(DIVIDER_LINE)

                attempts = max(1, max_attempts)
                for attempt in range(1, attempts + 1):
                    ok = await self.broadcaster.broadcast_command(
                        ControlCommand.STOP, duration_s=DEFAULT_BROADCAST_DURATION_S
                    )
                    if not ok:
                        print("⚠️ STOP broadcast failed to transmit; robots may still be running.")
                        break

                    flush_start = time.time()
                    await asyncio.sleep(POST_STOP_FLUSH_SECONDS)
                    still_active = sorted(
                        rid for rid, ts in self._last_rx_by_robot.items() if ts >= flush_start
                    )
                    if not still_active:
                        print("✅ STOP broadcast finished! All robots halted.")
                        break

                    if attempt < attempts:
                        print(
                            f"⚠️ Robots {still_active} still broadcasting after STOP "
                            f"(attempt {attempt}/{attempts}); re-broadcasting STOP..."
                        )
                    else:
                        print(
                            f"⚠️ Robots {still_active} were still broadcasting after {attempts} STOP "
                            f"attempts. Press 'x' to re-broadcast STOP."
                        )

                if self.current_run_entries:
                    self.save_run()
                else:
                    self._reset_run_state()
            finally:
                self._stopping = False

    def save_run(self) -> Path | None:
        """Saves current run entries into a timestamped JSON file."""
        if not self.current_run_entries:
            return None

        self.output_dir.mkdir(parents=True, exist_ok=True)
        timestamp_str = datetime.now().strftime(TIMESTAMP_FILE_FMT)
        filename = f"run_{self.run_number:02d}_{timestamp_str}.json"
        filepath = self.output_dir / filename

        sorted_entries = sorted(
            self.current_run_entries, key=lambda row: (row.time_stamp, row.robot_id)
        )

        with filepath.open("w", encoding="utf-8") as f:
            json.dump([entry.to_dict() for entry in sorted_entries], f, indent=2)

        robot_counts: dict[int, int] = {}
        for entry in sorted_entries:
            robot_counts[entry.robot_id] = robot_counts.get(entry.robot_id, 0) + 1

        print(f"\n{DIVIDER_LINE}")
        print(f"✅ RUN #{self.run_number} COMPLETE & SAVED!")
        print(f"📁 File: {filepath}")
        print(f"📊 Total log entries: {len(sorted_entries)}")
        for rid, count in sorted(robot_counts.items()):
            print(f"   • Robot {rid} (Channel {rid}): {count} rows")
        print(f"{DIVIDER_LINE}\n")

        self.run_number += 1
        self._reset_run_state()
        print("🎯 Ready for the next run. Press 's' + ENTER to broadcast START!\n")
        return filepath


def print_help(scenario: Scenario = ACTIVE_SCENARIO, max_duration_s: float = MAX_RUN_DURATION_SECONDS) -> None:
    """Prints the interactive Central Hub command menu."""
    max_dur_str = f"{int(max_duration_s)}s (auto-stops & saves)" if max_duration_s > 0 else "Disabled"
    scenario_choices = ", ".join(str(s) for s in Scenario)
    print(
        f"""
================================================================
  KIT SYDSEN - LEGO SPIKE Digital Twin Central Hub (Broadcast)
  • Active Scenario  : {scenario} (code {int(scenario_code_from_name(scenario))})
  • Outgoing Control : BLE Channel {CONTROL_CHANNEL} (All robots observe Ch {CONTROL_CHANNEL})
  • Incoming Logs    : BLE Channels 1..{MAX_ROBOTS} (1 channel per robot)
  • Connections      : NONE (100% Connectionless BLE Broadcast)
================================================================
  [s] or ENTER      : Broadcast START + scenario on Channel {CONTROL_CHANNEL}
  [x] or [q]        : Broadcast STOP on Channel {CONTROL_CHANNEL} (halts all robots)
  [scenario <name>] : Switch scenario ({scenario_choices})
  [status]          : Show standby robots & current run statistics
  [save]            : Force save current run to JSON immediately
  [help]            : Show this menu
  [exit]            : Quit program
  Auto-Save    : Automatically saves run after {int(INACTIVITY_TIMEOUT_SECONDS)}s without logs (or when 0 infected)
  Max Duration : {max_dur_str}
================================================================
"""
    )


def print_status(hub: CentralHub) -> None:
    """Prints detected standby robots and current run statistics."""
    print("\n--- Central Hub Broadcast Status ---")
    print(f"Active Scenario   : {hub.scenario}")
    print(f"Outgoing Channel  : {CONTROL_CHANNEL}")
    print(f"Listening Channels: 1..{MAX_ROBOTS}")
    print(f"Robots Seen in Standby ({len(hub.standby_robots)}):")
    if not hub.standby_robots:
        print("  • (None detected yet - start src/run_robot.py on the hubs)")
    else:
        for rid, robot in sorted(hub.standby_robots.items()):
            ago = time.time() - robot.last_seen
            print(
                f"  • Robot {rid} (Channel {robot.channel}) | State: {robot.sir_state} | seen {ago:.0f}s ago"
            )
    print(f"Current Run      : #{hub.run_number}")
    print(f"Run Active       : {'YES' if hub.run_started else 'NO (Standby)'}")
    print(f"Buffered Entries : {len(hub.current_run_entries)}")
    print("------------------------------------\n")


async def keyboard_listener(hub: CentralHub) -> None:
    """Non-blocking console command loop."""
    print_help(scenario=hub.scenario, max_duration_s=hub.max_duration_s)
    while hub._running:
        try:
            line = await asyncio.to_thread(sys.stdin.readline)
            if not line:
                break
            cmd = line.strip().lower()

            parts = cmd.split(maxsplit=1)
            if cmd in START_COMMANDS:
                await hub.start_all()
            elif cmd in STOP_COMMANDS:
                await hub.stop_all()
            elif cmd in STATUS_COMMANDS:
                print_status(hub)
            elif parts and parts[0] in SCENARIO_COMMANDS:
                if len(parts) < 2:
                    valid = ", ".join(str(s) for s in Scenario)
                    print(f"Active scenario: {hub.scenario} (valid: {valid})")
                elif hub.run_started:
                    print("⚠️ Stop the active run ('x') before switching scenarios.")
                else:
                    try:
                        new_sc = hub.set_scenario(parts[1])
                        max_dur = f"{int(hub.max_duration_s)}s" if hub.max_duration_s > 0 else "Disabled"
                        print(
                            f"🔄 Scenario switched to '{new_sc}' (code {int(scenario_code_from_name(new_sc))}) | "
                            f"Max Duration: {max_dur}"
                        )
                    except ValueError as exc:
                        print(f"⚠️ {exc}")
            elif cmd in SAVE_COMMANDS:
                hub.save_run()
            elif cmd in HELP_COMMANDS:
                print_help(scenario=hub.scenario, max_duration_s=hub.max_duration_s)
            elif cmd in EXIT_COMMANDS:
                hub._running = False
                break
        except Exception as exc:
            print(f"Input error: {exc}")


async def run_central_hub() -> None:
    """Starts the passive BLE scanner and manages the experiment lifecycle."""
    hub = CentralHub()

    def ble_detection_callback(_device, advertisement_data):
        mfg_data = advertisement_data.manufacturer_data
        if LEGO_COMPANY_ID in mfg_data:
            decoded = decode_pybricks_payload(mfg_data[LEGO_COMPANY_ID])
            if decoded is not None:
                channel, values = decoded
                hub.handle_broadcast_packet(channel, values)

    scanner = BleakScanner(detection_callback=ble_detection_callback)
    await scanner.start()
    print(f"📡 Passive BLE Scanner active on Channels 1..{MAX_ROBOTS} (waiting for robots in Standby)...")

    kb_task = asyncio.create_task(keyboard_listener(hub))

    try:
        while hub._running:
            await asyncio.sleep(POLL_INTERVAL_SECONDS)

            if not hub._stopping and hub.is_max_duration_reached():
                print(
                    f"\n[END] Max run duration ({hub.max_duration_s:.0f}s) reached. "
                    "Stopping all robots and saving run..."
                )
                await hub.stop_all()
                continue

            if not hub._stopping and hub.is_simulation_finished():
                print("\n[END] No infected robots remaining. Stopping all robots and saving run...")
                await hub.stop_all()
                continue

            if not hub._stopping and hub.run_started and hub.current_run_entries and hub.last_packet_time is not None:
                elapsed = time.time() - hub.last_packet_time
                if elapsed >= hub.timeout_s:
                    print(
                        f"\n[AUTO-SAVE] No broadcasts on Channels 1..{MAX_ROBOTS} for {elapsed:.1f}s. Ending run..."
                    )
                    hub.save_run()

    except (KeyboardInterrupt, asyncio.CancelledError):
        print("\nShutting down Central Hub...")
    finally:
        hub._running = False
        hub.broadcaster.stop()
        kb_task.cancel()
        await scanner.stop()
        if hub.current_run_entries:
            hub.save_run()
        print("Central Hub stopped cleanly.")


def main() -> None:
    try:
        asyncio.run(run_central_hub())
    except KeyboardInterrupt:
        pass
