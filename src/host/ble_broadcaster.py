"""
Connectionless BLE broadcaster supporting:
1. Native Windows WinRT `BluetoothLEAdvertisementPublisher`
2. USB-tethered Android BLE Transmitter app via `adb forward tcp:8765 tcp:8765`
   (works on macOS, Linux, and Windows so laptops without raw BLE advertising
   can still receive all telemetry locally while delegating TX to Android).
"""

import asyncio
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

from host.ble_codec import encode_pybricks_payload
from shared.protocol import CONTROL_CHANNEL, LEGO_COMPANY_ID
from shared.sim_config import HOST_CONFIG

DEFAULT_BROADCAST_DURATION_S = HOST_CONFIG.broadcast_duration_ms / 1000.0
WINDOWS_PLATFORM = "win32"
ANDROID_BRIDGE_PORT = int(os.environ.get("SPIKE_ANDROID_BRIDGE_PORT", "8765"))
ANDROID_BRIDGE_HOST = "127.0.0.1"
FORCE_ANDROID_BRIDGE = os.environ.get("SPIKE_USE_ANDROID_BRIDGE", "").strip().lower() in (
    "1",
    "true",
    "yes",
)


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


class AndroidAdbBridge:
    """Forwards BLE broadcast payloads to a USB-connected Android phone over ADB."""

    def __init__(self, host: str = ANDROID_BRIDGE_HOST, port: int = ANDROID_BRIDGE_PORT):
        self.host = host
        self.port = port

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def _ensure_adb_forward(self) -> tuple[bool, str]:
        adb_bin = shutil.which("adb")
        if not adb_bin:
            return False, "adb not found in PATH"
        try:
            proc = subprocess.run(
                [adb_bin, "forward", f"tcp:{self.port}", f"tcp:{self.port}"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout).strip() or f"adb exit {proc.returncode}"
                return False, err
            return True, "ok"
        except Exception as exc:
            return False, str(exc)

    def _post_json(self, path: str, body: dict, timeout_s: float = 4.0) -> tuple[bool, str]:
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw else {}
                ok = bool(parsed.get("ok", resp.status == 200))
                msg = str(parsed.get("message") or parsed.get("error") or raw)
                return ok, msg
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
                return False, str(parsed.get("message") or parsed.get("error") or raw)
            except Exception:
                return False, f"HTTP {exc.code}: {raw}"
        except Exception as exc:
            return False, str(exc)

    def broadcast_payload(
        self,
        payload: bytes,
        duration_s: float = DEFAULT_BROADCAST_DURATION_S,
        label: str = "",
        company_id: int = LEGO_COMPANY_ID,
    ) -> tuple[bool, str]:
        fwd_ok, fwd_err = self._ensure_adb_forward()
        ok, msg = self._post_json(
            "/broadcast",
            {
                "payload_hex": payload.hex(),
                "duration_ms": int(round(duration_s * 1000)),
                "company_id": company_id,
                "label": label or f"Ch {payload[0] if payload else 0}",
            },
        )
        if not ok and not fwd_ok:
            return False, f"ADB bridge unavailable ({fwd_err}; {msg})"
        return ok, msg

    def stop(self) -> None:
        try:
            self._post_json("/stop", {}, timeout_s=1.0)
        except Exception:
            pass


class ChannelZeroBroadcaster:
    """Broadcasts connectionless Pybricks commands via WinRT or USB Android ADB bridge."""

    def __init__(
        self,
        channel: int = CONTROL_CHANNEL,
        android_bridge: AndroidAdbBridge | None = None,
    ):
        self.channel = channel
        self._publisher = None
        self._android_bridge = android_bridge or AndroidAdbBridge()
        self._used_android_bridge = False

    def stop(self) -> None:
        """Stops any active BLE advertisement publisher."""
        if self._publisher is not None:
            try:
                self._publisher.stop()
            except Exception:
                pass
            self._publisher = None
        if self._used_android_bridge:
            self._android_bridge.stop()
            self._used_android_bridge = False

    async def broadcast_on_channel(
        self,
        channel: int,
        value,
        duration_s: float = DEFAULT_BROADCAST_DURATION_S,
        label: str = "",
    ) -> bool:
        """
        Broadcasts `value` on `channel` for `duration_s` seconds, then stops.
        Uses WinRT on Windows (unless SPIKE_USE_ANDROID_BRIDGE=1) and the USB
        Android ADB bridge on macOS/Linux (or as fallback on Windows).
        """
        self.stop()
        payload = encode_pybricks_payload(channel, value)
        desc = label or f"Ch {channel} -> {value}"

        if sys.platform != WINDOWS_PLATFORM or FORCE_ANDROID_BRIDGE:
            ok, msg = await asyncio.to_thread(
                self._android_bridge.broadcast_payload,
                payload,
                duration_s,
                desc,
                LEGO_COMPANY_ID,
            )
            if ok:
                self._used_android_bridge = True
                print(f"📱 [Android ADB BLE] Transmitting {desc} ({payload.hex()})")
                if duration_s > 0:
                    await asyncio.sleep(duration_s)
                self._used_android_bridge = False
                return True

            print(
                f"⚠️ [Android ADB BLE] Could not transmit via USB Android phone: {msg}\n"
                f"   Ensure the phone is USB-connected with 'SPIKE BLE Transmitter' open.\n"
                f"   Encoded Channel {channel} payload: {payload.hex()}"
            )
            return False

        try:
            pub = _create_winrt_publisher(payload)
            pub.start()
            self._publisher = pub
            await asyncio.sleep(duration_s)
            return True
        except Exception as exc:
            # Fallback to USB-connected Android bridge if Windows BLE advertising fails
            ok, msg = await asyncio.to_thread(
                self._android_bridge.broadcast_payload,
                payload,
                duration_s,
                desc,
                LEGO_COMPANY_ID,
            )
            if ok:
                self._used_android_bridge = True
                print(f"📱 [Android ADB BLE fallback] Transmitting {desc} ({payload.hex()})")
                if duration_s > 0:
                    await asyncio.sleep(duration_s)
                self._used_android_bridge = False
                return True

            print(
                f"❌ Failed to broadcast on BLE Channel {channel}: {type(exc).__name__}: {exc}\n"
                f"   (Android ADB fallback also failed: {msg})"
            )
            return False
        finally:
            self.stop()

    async def broadcast_command(
        self, value, duration_s: float = DEFAULT_BROADCAST_DURATION_S
    ) -> bool:
        """
        Broadcasts `value` on `self.channel` for `duration_s` seconds, then stops.
        Returns True if transmitted over BLE hardware, False on unsupported OS or error.
        """
        return await self.broadcast_on_channel(
            self.channel,
            value,
            duration_s=duration_s,
            label=f"Ch {self.channel} -> {value}",
        )
