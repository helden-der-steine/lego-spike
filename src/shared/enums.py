"""
Domain enums shared across the host PC and LEGO SPIKE Prime hubs.

On CPython (host PC), these inherit from `enum.IntEnum` / `enum.StrEnum`.
On Pybricks MicroPython (which omits stdlib `enum` to save flash/RAM),
they fall back to lightweight attribute classes with identical string/int values.
"""

from shared._compat import IntEnum, StrEnum


class AgentType(StrEnum):
    """Robot rotation direction when turning away from edges or obstacles."""

    CLOCKWISE = "A"
    COUNTER_CLOCKWISE = "B"


class PortLetter(StrEnum):
    """Valid SPIKE Prime hub hardware port letters."""

    A = "A"
    B = "B"
    C = "C"
    D = "D"
    E = "E"
    F = "F"


class Zone(StrEnum):
    """Arena color zones and initial unknown zone marker."""

    RED = "Red"
    GREEN = "Green"
    BLUE = "Blue"
    YELLOW = "Yellow"
    UNKNOWN = "0"


class Scenario(StrEnum):
    """Selectable simulation scenario loaded onto robots and host."""

    DEFAULT = "default"
    DEADLY_ILLNESS = "deadly_illness"
    LOCKDOWN = "lockdown"
    RE_INFECTION = "re_infection"
    VACCINATION = "vaccination"


class ScenarioCode(IntEnum):
    """Compact integer scenario codes transmitted over BLE Channel 0 with START."""

    DEFAULT = 0
    DEADLY_ILLNESS = 1
    LOCKDOWN = 2
    RE_INFECTION = 3
    VACCINATION = 4


class SIRState(StrEnum):
    """Epidemiological SIR/SIRD/SIRV states."""

    SUSCEPTIBLE = "S"
    INFECTED = "I"
    RECOVERED = "R"
    VACCINATED = "V"
    DEAD = "D"
    UNKNOWN = "?"


class VaccinatedStatus(StrEnum):
    """Human-readable vaccination flag emitted in telemetry logs."""

    YES = "Yes"
    NO = "No"


class ControlCommand(IntEnum):
    """Commands broadcast by the host PC on BLE Channel 0."""

    START = 1
    STOP = 2


class EventName(StrEnum):
    """Telemetry log event names."""

    SAMPLE = "Sample"
    START = "Start"
    CHANGE_ZONE = "change_zone"
    INFECTION = "Infection"
    RECOVERY = "Recovery"
    DEATH = "Death"
    VACCINATION = "Vaccination"


class EventCode(StrEnum):
    """Compact 1-character event codes transmitted over BLE."""

    SAMPLE = "S"
    START = "A"
    CHANGE_ZONE = "Z"
    INFECTION = "I"
    RECOVERY = "R"
    DEATH = "D"
    VACCINATION = "V"


class NavState(StrEnum):
    """ZoneNavigator state-machine states."""

    DRIVE = "DRIVE"
    BACKUP = "BACKUP"
    TURN = "TURN"
    OBSTACLE_BACKUP = "OBSTACLE_BACKUP"
