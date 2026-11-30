package de.kit.spikeble

import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothManager
import android.bluetooth.le.AdvertiseCallback
import android.bluetooth.le.AdvertiseData
import android.bluetooth.le.AdvertiseSettings
import android.bluetooth.le.BluetoothLeAdvertiser
import android.content.Context
import android.os.Handler
import android.os.Looper

/**
 * Connectionless BLE Advertiser for LEGO Pybricks broadcasts (Manufacturer ID 0x0397).
 *
 * The laptop receives all incoming robot telemetry; this Android app is dedicated
 * exclusively to transmitting outgoing BLE Manufacturer Data advertisements.
 */
class BleBroadcaster(
    context: Context,
    private val onStatusChange: (isBroadcasting: Boolean, message: String) -> Unit,
) {
    private val bluetoothManager =
        context.getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager
    private val adapter: BluetoothAdapter?
        get() = bluetoothManager.adapter

    private val handler = Handler(Looper.getMainLooper())
    private var activeCallback: AdvertiseCallback? = null
    private var stopRunnable: Runnable? = null

    fun isBluetoothEnabled(): Boolean = adapter?.isEnabled == true

    fun isAdvertisingSupported(): Boolean =
        adapter?.isMultipleAdvertisementSupported == true && adapter?.bluetoothLeAdvertiser != null

    /**
     * Encodes a Pybricks channel + scalar/list payload and broadcasts it over BLE.
     */
    fun broadcastEncoded(
        channel: Int,
        data: Any,
        description: String,
        durationMs: Long = PybricksProtocol.DEFAULT_BROADCAST_DURATION_MS,
        onResult: ((Boolean, String) -> Unit)? = null,
    ) {
        val payload = try {
            PybricksBleCodec.encode(channel, data)
        } catch (e: Exception) {
            val msg = "Encode error: ${e.message}"
            onStatusChange(false, msg)
            onResult?.invoke(false, msg)
            return
        }
        broadcastRaw(
            payload = payload,
            companyId = PybricksProtocol.LEGO_COMPANY_ID,
            description = description,
            durationMs = durationMs,
            onResult = onResult,
        )
    }

    /**
     * Broadcasts raw Manufacturer Specific Data bytes under `companyId` (default 0x0397).
     * If `durationMs > 0`, stops automatically after `durationMs`.
     * If `durationMs <= 0`, advertises continuously until [stopBroadcast] is called.
     */
    @SuppressLint("MissingPermission")
    fun broadcastRaw(
        payload: ByteArray,
        companyId: Int = PybricksProtocol.LEGO_COMPANY_ID,
        description: String = "Raw payload",
        durationMs: Long = PybricksProtocol.DEFAULT_BROADCAST_DURATION_MS,
        onResult: ((Boolean, String) -> Unit)? = null,
    ) {
        handler.post {
            stopBroadcastInternal(silent = true)

            val btAdapter = adapter
            if (btAdapter == null || !btAdapter.isEnabled) {
                val msg = "Bluetooth is off. Enable Bluetooth on the phone."
                onStatusChange(false, msg)
                onResult?.invoke(false, msg)
                return@post
            }

            val advertiser: BluetoothLeAdvertiser? = btAdapter.bluetoothLeAdvertiser
            if (advertiser == null) {
                val msg = "This Android device does not support BLE advertising."
                onStatusChange(false, msg)
                onResult?.invoke(false, msg)
                return@post
            }

            val settings = AdvertiseSettings.Builder()
                .setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_LOW_LATENCY)
                .setTxPowerLevel(AdvertiseSettings.ADVERTISE_TX_POWER_HIGH)
                .setConnectable(false)
                .setTimeout(0)
                .build()

            val advertiseData = AdvertiseData.Builder()
                .setIncludeDeviceName(false)
                .setIncludeTxPowerLevel(false)
                .addManufacturerData(companyId, payload)
                .build()

            val hex = PybricksBleCodec.toHex(payload)
            val ch = if (payload.isNotEmpty()) payload[0].toInt() and 0xFF else -1
            val companyHex = "0x%04X".format(companyId)
            val modeLabel = if (durationMs > 0) "${durationMs / 1000.0}s" else "continuous"

            val callback = object : AdvertiseCallback() {
                override fun onStartSuccess(settingsInEffect: AdvertiseSettings) {
                    val self = this
                    handler.post onSuccess@{
                        if (activeCallback !== self) return@onSuccess
                        val msg = "TX [$modeLabel]: $description\nCh $ch | $companyHex | $hex"
                        onStatusChange(true, msg)
                        onResult?.invoke(true, msg)

                        if (durationMs > 0) {
                            stopRunnable?.let { handler.removeCallbacks(it) }
                            val runnable = Runnable {
                                if (activeCallback !== self) return@Runnable
                                stopBroadcastInternal(silent = true)
                                onStatusChange(false, "Sent: $description\nCh $ch | $companyHex | $hex")
                            }
                            stopRunnable = runnable
                            handler.postDelayed(runnable, durationMs)
                        }
                    }
                }

                override fun onStartFailure(errorCode: Int) {
                    val self = this
                    val reason = when (errorCode) {
                        ADVERTISE_FAILED_DATA_TOO_LARGE -> "Payload too large"
                        ADVERTISE_FAILED_TOO_MANY_ADVERTISERS -> "Too many active advertisers"
                        ADVERTISE_FAILED_ALREADY_STARTED -> "Already advertising"
                        ADVERTISE_FAILED_INTERNAL_ERROR -> "Internal BLE error"
                        ADVERTISE_FAILED_FEATURE_UNSUPPORTED -> "BLE advertising unsupported"
                        else -> "Error code $errorCode"
                    }
                    handler.post onFailure@{
                        if (activeCallback !== self) return@onFailure
                        stopRunnable?.let { handler.removeCallbacks(it) }
                        stopRunnable = null
                        activeCallback = null
                        val msg = "BLE broadcast failed: $reason"
                        onStatusChange(false, msg)
                        onResult?.invoke(false, msg)
                    }
                }
            }

            activeCallback = callback
            try {
                advertiser.startAdvertising(settings, advertiseData, callback)
            } catch (_: SecurityException) {
                activeCallback = null
                val msg = "Missing BLUETOOTH_ADVERTISE permission on phone."
                onStatusChange(false, msg)
                onResult?.invoke(false, msg)
                return@post
            }
        }
    }

    fun stopBroadcast(silent: Boolean = false) {
        handler.post { stopBroadcastInternal(silent) }
    }

    @SuppressLint("MissingPermission")
    private fun stopBroadcastInternal(silent: Boolean) {
        stopRunnable?.let { handler.removeCallbacks(it) }
        stopRunnable = null

        val cb = activeCallback
        activeCallback = null
        if (cb != null) {
            try {
                adapter?.bluetoothLeAdvertiser?.stopAdvertising(cb)
            } catch (_: Exception) {
            }
        }
        if (!silent) {
            onStatusChange(false, "Idle — broadcast stopped.")
        }
    }

    fun release() {
        stopBroadcastInternal(silent = true)
    }
}
