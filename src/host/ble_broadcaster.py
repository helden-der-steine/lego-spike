"""
Connectionless BLE broadcaster for Windows using WinRT BluetoothLEAdvertisementPublisher.
"""

import asyncio
import sys

from host.ble_codec import encode_pybricks_payload
from shared.protocol import CONTROL_CHANNEL, LEGO_COMPANY_ID
from shared.sim_config import HOST_CONFIG

DEFAULT_BROADCAST_DURATION_S = HOST_CONFIG.broadcast_duration_ms / 1000.0
WINDOWS_PLATFORM = "win32"


def _create_winrt_publisher(payload: bytes):
    """
    Creates a Windows BluetoothLEAdvertisementPublisher configured with
    LEGO Company ID (0x0397) and the given Pybricks payload bytes.
    Supports both `winrt` (installed with bleak) and legacy `winsdk`.
    """
    try:
        from winrt.windows.devices.bluetooth.advertisement import (
            BluetoothLEAdvertisementPublisher,
            BluetoothLEManufacturerData,
        )
        from winrt.windows.storage.streams import Buffer, DataWriter

        try:
            buf = Buffer(len(payload))
            buf.length = buf.capacity
            with memoryview(buf) as mv:
                mv[:] = payload
        except Exception:
            writer = DataWriter()
            writer.write_bytes(payload)
            buf = writer.detach_buffer()

        mfg = BluetoothLEManufacturerData(LEGO_COMPANY_ID, buf)
        pub = BluetoothLEAdvertisementPublisher()
        pub.advertisement.manufacturer_data.append(mfg)
        return pub
    except ImportError:
        from winsdk.windows.devices.bluetooth.advertisement import (
            BluetoothLEAdvertisementPublisher,
            BluetoothLEManufacturerData,
        )
        from winsdk.windows.storage.streams import DataWriter

        writer = DataWriter()
        writer.write_bytes(list(payload))
        buf = writer.detach_buffer()

        mfg = BluetoothLEManufacturerData()
        mfg.company_id = LEGO_COMPANY_ID
        mfg.data = buf

        pub = BluetoothLEAdvertisementPublisher()
        pub.advertisement.manufacturer_data.append(mfg)
        return pub


def _enum_name(value) -> str:
    """Returns an enum's `.name` if present, otherwise `str(value)`."""
    return getattr(value, "name", str(value))


def _attach_status_monitor(pub) -> tuple[list[tuple[str, str]], object | None]:
    """Attaches a `status_changed` listener if supported by `pub`."""
    events: list[tuple[str, str]] = []
    if not hasattr(pub, "add_status_changed"):
        return events, None

    def _on_status_changed(_sender, args) -> None:
        try:
            events.append((_enum_name(args.status), _enum_name(args.error)))
        except Exception:
            pass

    try:
        token = pub.add_status_changed(_on_status_changed)
    except Exception:
        return events, None
    return events, token


def _check_publish_outcome(
    channel: int,
    payload: bytes,
    pub,
    events: list[tuple[str, str]],
) -> bool:
    """Prints diagnostic errors if the WinRT publisher did not reach STARTED; returns True iff STARTED."""
    final_status = _enum_name(pub.status) if hasattr(pub, "status") else "STARTED"
    errors = list(dict.fromkeys(err for _, err in events if err not in ("SUCCESS", "0")))

    if final_status == "STARTED" and not errors:
        return True

    error_detail = ", ".join(errors) if errors else "none"
    print(
        f"❌ BLE Channel {channel} broadcast did not transmit "
        f"(payload={payload.hex()}, {len(payload)} bytes, status={final_status}, error={error_detail})."
    )
    if "RESOURCE_IN_USE" in errors:
        print(
            "   Hint: Windows reported RESOURCE_IN_USE — another BLE advertiser "
            "(e.g. Phone Link, Cross-Device, Nearby Sharing, or Swift Pair) may be occupying "
            "the adapter's legacy advertising slot."
        )
    return False


class ChannelZeroBroadcaster:
    """Broadcasts connectionless Pybricks control commands on BLE Channel 0."""

    def __init__(self, channel: int = CONTROL_CHANNEL):
        self.channel = channel
        self._publisher = None

    def stop(self) -> None:
        """Stops any active BLE advertisement publisher."""
        if self._publisher is not None:
            try:
                self._publisher.stop()
            except Exception:
                pass
            self._publisher = None

    async def broadcast_command(
        self, value, duration_s: float = DEFAULT_BROADCAST_DURATION_S
    ) -> bool:
        """
        Broadcasts `value` on `self.channel` for `duration_s` seconds, then stops.
        Returns True if transmitted over BLE hardware, False on unsupported OS or error.
        """
        self.stop()
        payload = encode_pybricks_payload(self.channel, value)

        if sys.platform != WINDOWS_PLATFORM:
            print(
                f"⚠️ [OS Notice] Raw BLE Manufacturer Data advertising requires Windows (current OS: {sys.platform}).\n"
                f"   Encoded Channel {self.channel} payload: {payload.hex()}"
            )
            return False

        pub = None
        token = None
        try:
            pub = _create_winrt_publisher(payload)
            status_events, token = _attach_status_monitor(pub)
            pub.start()
            self._publisher = pub
            await asyncio.sleep(duration_s)
            return _check_publish_outcome(self.channel, payload, pub, status_events)
        except Exception as exc:
            print(f"❌ Failed to broadcast on BLE Channel {self.channel}: {type(exc).__name__}: {exc}")
            return False
        finally:
            if pub is not None and token is not None and hasattr(pub, "remove_status_changed"):
                try:
                    pub.remove_status_changed(token)
                except Exception:
                    pass
            self.stop()
