"""
SIR (Susceptible-Infected-Recovered) epidemic state machine and peer co-location tracking.

Pure Python so it can run on both the Pybricks hub (MicroPython) and host unit tests.
"""

import random

from shared.enums import SIRState, Zone
from shared.models import PeerStatus
from shared.sim_config import (
    ALLOW_INFECTED_VACCINATION,
    INFECTION_CHECK_INTERVAL_MS,
    INFECTION_CONTACT_MS,
    INFECTION_PROB_PER_SEC,
    PEER_CONTACT_TIMEOUT_MS,
    PEER_STATE_TIMEOUT_MS,
    RECOVERY_DURATION_MS,
    VACCINATION_CHECK_INTERVAL_MS,
    VACCINATION_DWELL_MS,
    VACCINATION_PROB_PER_SEC,
    VACCINATION_START_MS,
    VACCINATION_ZONE,
)


class SIRSimulation:
    """Tracks this robot's SIR/V state, zone co-location timers, and peer states."""

    def __init__(self, initial_infected=False, initial_vaccinated=False, allow_infected_vaccination=None):
        self.initial_infected = initial_infected
        self.initial_vaccinated = initial_vaccinated
        self.allow_infected_vaccination = allow_infected_vaccination
        if initial_infected:
            self.sir_state = SIRState.INFECTED
        elif initial_vaccinated:
            self.sir_state = SIRState.VACCINATED
        else:
            self.sir_state = SIRState.SUSCEPTIBLE
        self.infected_since_ms = 0 if initial_infected else None
        self.current_zone = Zone.UNKNOWN
        self.peers = {}  # robot_id -> PeerStatus
        self.vaccination_zone_enter_ms = None
        self.last_vaccination_roll_ms = None

    def reset_run(self):
        """Resets run-scoped peer tracking, infection timer, and vaccination timer."""
        self.peers.clear()
        self.infected_since_ms = 0 if self.sir_state == SIRState.INFECTED else None
        self.clear_vaccination_timer()

    def clear_vaccination_timer(self):
        """Clears vaccination zone dwell and roll timers."""
        self.vaccination_zone_enter_ms = None
        self.last_vaccination_roll_ms = None

    def clear_peer_contact(self, other_id=None):
        """Clears co-location contact timers for one peer, or all peers if `other_id` is None."""
        if other_id is None:
            for peer in self.peers.values():
                peer.contact_start_ms = None
                peer.last_roll_ms = None
        elif other_id in self.peers:
            self.peers[other_id].contact_start_ms = None
            self.peers[other_id].last_roll_ms = None

    def observe_peer_packet(self, other_id, other_state, other_zone, now_ms):
        """Records a decoded peer telemetry broadcast."""
        peer = self.peers.get(other_id)
        if peer is None:
            self.peers[other_id] = PeerStatus(
                state=other_state,
                zone=other_zone,
                last_seen_ms=now_ms,
            )
        else:
            peer.state = other_state
            peer.zone = other_zone
            peer.last_seen_ms = now_ms

    def expire_stale_peer(self, ch, now_ms):
        """Expires contact and state records for a peer channel that has gone silent."""
        peer = self.peers.get(ch)
        if peer is None:
            return
        silent_ms = now_ms - peer.last_seen_ms
        if silent_ms > PEER_STATE_TIMEOUT_MS:
            self.peers.pop(ch, None)
        elif silent_ms > PEER_CONTACT_TIMEOUT_MS:
            peer.contact_start_ms = None
            peer.last_roll_ms = None

    def _should_roll_infection(self, peer, now_ms):
        """Enforces one infection roll per INFECTION_CHECK_INTERVAL_MS after contact threshold."""
        if peer.last_roll_ms is None:
            peer.last_roll_ms = now_ms
            return True
        if now_ms - peer.last_roll_ms >= INFECTION_CHECK_INTERVAL_MS:
            peer.last_roll_ms = now_ms
            return True
        return False

    def check_zone_infection(self, now_ms):
        """
        Evaluates co-location with infected peers in the same valid zone.

        If this robot is susceptible and shares a valid zone with an infected peer for
        at least INFECTION_CONTACT_MS, rolls once per second with INFECTION_PROB_PER_SEC.
        Returns the infecting peer's ID if infection occurred, else None.
        """
        if self.sir_state != SIRState.SUSCEPTIBLE or self.current_zone == Zone.UNKNOWN:
            self.clear_peer_contact()
            return None

        for other_id, peer in list(self.peers.items()):
            if now_ms - peer.last_seen_ms > PEER_CONTACT_TIMEOUT_MS:
                peer.contact_start_ms = None
                peer.last_roll_ms = None
                continue

            if peer.state == SIRState.INFECTED and peer.zone == self.current_zone:
                if peer.contact_start_ms is None:
                    peer.contact_start_ms = now_ms
                elif now_ms - peer.contact_start_ms >= INFECTION_CONTACT_MS:
                    if self._should_roll_infection(peer, now_ms) and random.random() < INFECTION_PROB_PER_SEC:
                        self.sir_state = SIRState.INFECTED
                        self.infected_since_ms = now_ms
                        self.clear_peer_contact()
                        return other_id
            else:
                peer.contact_start_ms = None
                peer.last_roll_ms = None

        return None

    def check_recovery(self, now_ms):
        """
        Transitions an infected robot to recovered once it has been infected
        for at least RECOVERY_DURATION_MS. Returns True if recovery occurred.
        """
        if self.sir_state != SIRState.INFECTED:
            return False
        if self.infected_since_ms is None:
            self.infected_since_ms = now_ms
            return False
        if now_ms - self.infected_since_ms >= RECOVERY_DURATION_MS:
            self.sir_state = SIRState.RECOVERED
            self.infected_since_ms = None
            return True
        return False

    def _can_be_vaccinated(self):
        """Returns True if this robot's current state is eligible for vaccination."""
        if self.sir_state == SIRState.SUSCEPTIBLE:
            return True
        allow_infected = (
            ALLOW_INFECTED_VACCINATION
            if self.allow_infected_vaccination is None
            else self.allow_infected_vaccination
        )
        return allow_infected and self.sir_state == SIRState.INFECTED

    def _should_roll_vaccination(self, now_ms):
        """Enforces one vaccination roll per VACCINATION_CHECK_INTERVAL_MS after dwell threshold."""
        if self.last_vaccination_roll_ms is None:
            self.last_vaccination_roll_ms = now_ms
            return True
        if now_ms - self.last_vaccination_roll_ms >= VACCINATION_CHECK_INTERVAL_MS:
            self.last_vaccination_roll_ms = now_ms
            return True
        return False

    def check_vaccination(self, now_ms):
        """
        Evaluates zone-based vaccination once `now_ms >= VACCINATION_START_MS`.

        If an eligible robot stays in `VACCINATION_ZONE` for at least `VACCINATION_DWELL_MS`,
        rolls once per `VACCINATION_CHECK_INTERVAL_MS` with `VACCINATION_PROB_PER_SEC`.
        Vaccinated ('V') robots are completely immune and cannot transmit infection.
        Returns True if vaccination occurred.
        """
        if now_ms < VACCINATION_START_MS or not self._can_be_vaccinated():
            self.clear_vaccination_timer()
            return False

        if self.current_zone != VACCINATION_ZONE:
            self.clear_vaccination_timer()
            return False

        if self.vaccination_zone_enter_ms is None:
            self.vaccination_zone_enter_ms = now_ms
            return False

        if now_ms - self.vaccination_zone_enter_ms >= VACCINATION_DWELL_MS:
            if self._should_roll_vaccination(now_ms) and random.random() < VACCINATION_PROB_PER_SEC:
                self.sir_state = SIRState.VACCINATED
                self.infected_since_ms = None
                self.clear_peer_contact()
                self.clear_vaccination_timer()
                return True

        return False
