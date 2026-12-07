"""
Shared BLE broadcast protocol constants, event mappings, and telemetry builders.

This module is pure Python (no Pybricks or host-only imports) so it can run
on both the LEGO SPIKE Prime hub (MicroPython) and the host PC.
"""

from shared.enums import ControlCommand, EventCode, EventName, Scenario, ScenarioCode
from shared.models import NO_CONTACT_ID, TelemetryEntry
from shared.sim_config import MAX_ROBOTS

# LEGO System A/S Bluetooth SIG Company ID (0x97, 0x03 little-endian)
LEGO_COMPANY_ID = 0x0397

# Connectionless BLE channel allocation
CONTROL_CHANNEL = 0  # Laptop broadcasts START/STOP on Channel 0
ROBOT_CHANNELS = tuple(range(1, MAX_ROBOTS + 1))

# Legacy string command forms accepted from Channel 0
CMD_START_STR = "START"
CMD_STOP_STR = "STOP"

# Standby heartbeat tag broadcast by robots on their own channel
STANDBY_TAG = "STANDBY"

EVENT_NAME_TO_CODE = {
    EventName.SAMPLE: EventCode.SAMPLE,
    EventName.START: EventCode.START,
    EventName.CHANGE_ZONE: EventCode.CHANGE_ZONE,
    EventName.INFECTION: EventCode.INFECTION,
    EventName.RECOVERY: EventCode.RECOVERY,
    EventName.DEATH: EventCode.DEATH,
    EventName.VACCINATION: EventCode.VACCINATION,
}

EVENT_CODE_TO_NAME = {
    code: name for name, code in EVENT_NAME_TO_CODE.items()
}

SCENARIO_NAME_TO_CODE = {
    Scenario.DEFAULT: ScenarioCode.DEFAULT,
    Scenario.DEADLY_ILLNESS: ScenarioCode.DEADLY_ILLNESS,
    Scenario.LOCKDOWN: ScenarioCode.LOCKDOWN,
    Scenario.RE_INFECTION: ScenarioCode.RE_INFECTION,
    Scenario.VACCINATION: ScenarioCode.VACCINATION,
}

SCENARIO_CODE_TO_NAME = {
    code: name for name, code in SCENARIO_NAME_TO_CODE.items()
}


def event_code_from_name(event_name):
    """Maps a human-readable event name to its compact 1-char BLE event code."""
    return EVENT_NAME_TO_CODE.get(event_name, EventCode.SAMPLE)


def event_name_from_code(event_code):
    """Maps a compact 1-char BLE event code back to its event name."""
    return EVENT_CODE_TO_NAME.get(event_code, EventName.SAMPLE)


def scenario_code_from_name(scenario):
    """Maps a `Scenario` name to its compact integer BLE code."""
    return SCENARIO_NAME_TO_CODE.get(scenario, ScenarioCode.DEFAULT)


def scenario_name_from_code(code):
    """
    Resolves a BLE scenario code (int) or scenario name (str) back to a `Scenario`.
    Returns None if `code` is not a recognized scenario code or name.
    """
    if isinstance(code, bool):
        return None
    if isinstance(code, int):
        return SCENARIO_CODE_TO_NAME.get(code)
    if isinstance(code, str) and code in SCENARIO_NAME_TO_CODE:
        return SCENARIO_CODE_TO_NAME[SCENARIO_NAME_TO_CODE[code]]
    return None


def build_start_command(scenario):
    """Builds the BLE Channel 0 START tuple `(ControlCommand.START, scenario_code)`."""
    return (int(ControlCommand.START), int(scenario_code_from_name(scenario)))


def _matches_cmd_token(token, int_cmd, str_cmd):
    return (not isinstance(token, bool) and token == int_cmd) or token == str_cmd


def parse_control_command(obs):
    """
    Parses a BLE Channel 0 observation into `(command, scenario)`.

    Supports both bare commands (`1`, `2`, `"START"`, `"STOP"`) and tuple payloads
    such as `(1, scenario_code)` or `("START", "lockdown")`.
    Returns `(None, None)` when no valid command is present; `scenario` is None
    for `STOP`, bare `START`, or unrecognized scenario payloads.
    """
    if obs is None:
        return None, None

    if isinstance(obs, (tuple, list)):
        if len(obs) == 0:
            return None, None
        first = obs[0]
        if _matches_cmd_token(first, ControlCommand.START, CMD_START_STR):
            scenario = scenario_name_from_code(obs[1]) if len(obs) >= 2 else None
            return ControlCommand.START, scenario
        if _matches_cmd_token(first, ControlCommand.STOP, CMD_STOP_STR):
            return ControlCommand.STOP, None
        return None, None

    if _matches_cmd_token(obs, ControlCommand.START, CMD_START_STR):
        return ControlCommand.START, None
    if _matches_cmd_token(obs, ControlCommand.STOP, CMD_STOP_STR):
        return ControlCommand.STOP, None
    return None, None


def build_telemetry_entry(
    timestamp_s,
    robot_id,
    event_name,
    zone,
    sir_state,
    agent_type,
    vaccinated,
    contact_id=NO_CONTACT_ID,
):
    """Constructs a standardized `TelemetryEntry` dataclass."""
    return TelemetryEntry(
        time_stamp=timestamp_s,
        robot_id=robot_id,
        event=event_name,
        zone=zone,
        sir_state=sir_state,
        contact_id=contact_id,
        agent_type=agent_type,
        vaccinated=vaccinated,
    )
