"""
Shared dataclass models for configuration, telemetry, and peer state.
"""

from shared._compat import dataclass
from shared.enums import AgentType, EventName, PortLetter, SIRState, Scenario, VaccinatedStatus, Zone

NO_CONTACT_ID = "—"


@dataclass(frozen=True)
class SimulationConfig:
    scenario: Scenario = Scenario.DEFAULT
    enable_movement: bool = True
    max_robots: int = 10
    infection_contact_ms: int = 30000
    infection_check_interval_ms: int = 1000
    infection_prob_per_sec: float = 0.05
    recovery_duration_ms: int = 120000
    log_interval_ms: int = 5000
    peer_contact_timeout_ms: int = 2500
    peer_state_timeout_ms: int = 15000


@dataclass(frozen=True)
class DeadlyIllnessConfig:
    death_delay_ms: int = 45000
    death_check_interval_ms: int = 1000
    death_prob_per_sec: float = 0.003


@dataclass(frozen=True)
class LockdownConfig:
    lockdown_start_ms: int = 60000
    lockdown_infection_prob_per_sec: float = 0.01


@dataclass(frozen=True)
class ReInfectionConfig:
    immunity_duration_ms: int = 60000
    max_run_duration_ms: int = 300000


@dataclass(frozen=True)
class VaccinationConfig:
    vaccination_start_ms: int = 60000
    vaccination_zone: Zone = Zone.GREEN
    vaccination_dwell_ms: int = 30000
    vaccination_check_interval_ms: int = 1000
    vaccination_prob_per_sec: float = 0.05
    allow_infected_vaccination: bool = False


@dataclass(frozen=True)
class ScenariosConfig:
    deadly_illness: DeadlyIllnessConfig = DeadlyIllnessConfig()
    lockdown: LockdownConfig = LockdownConfig()
    re_infection: ReInfectionConfig = ReInfectionConfig()
    vaccination: VaccinationConfig = VaccinationConfig()


@dataclass(frozen=True)
class NavigationConfig:
    drive_speed_mm_s: int = 35
    drive_accel_mm_s2: int = 100
    turn_speed_deg_s: int = 45
    turn_accel_deg_s2: int = 120
    edge_confirm_ms: int = 400
    backup_duration_ms: int = 1000
    edge_turn_min_deg: int = 45
    edge_turn_max_deg: int = 110
    zone_debounce_samples: int = 3
    ultrasonic_slot_ms: int = 150
    ultrasonic_guard_ms: int = 50
    obstacle_stop_mm: int = 190
    obstacle_resume_mm: int = 210
    obstacle_clear_samples: int = 1
    loop_tick_ms: int = 20


@dataclass(frozen=True)
class SpeakerConfig:
    start_freq_hz: int = 1000
    start_duration_ms: int = 200
    infection_freq_hz: int = 600
    recovery_freq_hz: int = 800
    death_freq_hz: int = 300
    vaccination_freq_hz: int = 1200
    event_duration_ms: int = 150
    stop_freq_hz: int = 400
    stop_duration_ms: int = 300


@dataclass(frozen=True)
class RedHSVConfig:
    hue_low_max: int = 15
    hue_high_min: int = 330
    min_saturation: int = 65


@dataclass(frozen=True)
class YellowHSVConfig:
    hue_min: int = 20
    hue_max: int = 55
    min_saturation: int = 55
    min_value: int = 35


@dataclass(frozen=True)
class GreenHSVConfig:
    hue_min: int = 95
    hue_max: int = 165
    min_saturation: int = 35


@dataclass(frozen=True)
class BlueHSVConfig:
    hue_min: int = 175
    hue_max: int = 235
    min_saturation: int = 60


@dataclass(frozen=True)
class ColorHSVConfig:
    min_zone_value: int = 22
    red: RedHSVConfig = RedHSVConfig()
    yellow: YellowHSVConfig = YellowHSVConfig()
    green: GreenHSVConfig = GreenHSVConfig()
    blue: BlueHSVConfig = BlueHSVConfig()


@dataclass(frozen=True)
class HardwareConfig:
    left_motor_port: PortLetter = PortLetter.C
    right_motor_port: PortLetter = PortLetter.D
    color_sensor_port: PortLetter = PortLetter.B
    distance_sensor_port: PortLetter = PortLetter.A
    wheel_diameter_mm: int = 56
    axle_track_mm: int = 112
    color_logger_sample_interval_ms: int = 500
    speaker: SpeakerConfig = SpeakerConfig()
    color_hsv: ColorHSVConfig = ColorHSVConfig()


@dataclass(frozen=True)
class HostConfig:
    inactivity_timeout_ms: int = 15000
    no_infected_end_ms: int = 5000
    max_run_duration_ms: int = 0
    broadcast_duration_ms: int = 3000
    poll_interval_ms: int = 500
    post_stop_flush_ms: int = 500
    logs_dir: str = "logs"


@dataclass(frozen=True)
class RobotConfig:
    agent_type: AgentType = AgentType.CLOCKWISE
    initial_infected: bool = False
    vaccinated: bool = False

    def vaccinated_label(self) -> VaccinatedStatus:
        """Human-readable vaccination label emitted in telemetry logs."""
        return VaccinatedStatus.YES if self.vaccinated else VaccinatedStatus.NO


@dataclass(frozen=True)
class AppConfig:
    simulation: SimulationConfig = SimulationConfig()
    scenarios: ScenariosConfig = ScenariosConfig()
    navigation: NavigationConfig = NavigationConfig()
    hardware: HardwareConfig = HardwareConfig()
    host: HostConfig = HostConfig()
    default_robot: RobotConfig = RobotConfig()
    robots: dict[int, RobotConfig] | None = None

    def robot_for(self, robot_id: int) -> RobotConfig:
        """Returns the RobotConfig for `robot_id`, falling back to `default_robot`."""
        if self.robots and robot_id in self.robots:
            return self.robots[robot_id]
        return self.default_robot


@dataclass(frozen=True)
class TelemetryEntry:
    """Standardized telemetry snapshot or event emitted by a robot."""

    time_stamp: float = 0.0
    robot_id: int = 1
    event: str = EventName.SAMPLE
    zone: str = Zone.UNKNOWN
    sir_state: str = SIRState.SUSCEPTIBLE
    contact_id: object = NO_CONTACT_ID
    agent_type: str = AgentType.CLOCKWISE
    vaccinated: str = VaccinatedStatus.NO

    def to_dict(self) -> dict[str, object]:
        """Serializes to the JSON telemetry log schema."""
        return {
            "Time_Stamp": self.time_stamp,
            "ID": self.robot_id,
            "Event": self.event,
            "Zone": self.zone,
            "SIR_State": self.sir_state,
            "Contact_ID": self.contact_id,
            "Agent_Type": self.agent_type,
            "Vaccinated": self.vaccinated,
        }


@dataclass
class PeerStatus:
    """Tracks the latest observed state, zone, and co-location timers of a peer robot."""

    state: str = SIRState.SUSCEPTIBLE
    zone: str = Zone.UNKNOWN
    last_seen_ms: int = 0
    contact_start_ms: int | None = None
    last_roll_ms: int | None = None
