package de.kit.spikeble

import android.Manifest
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.view.Gravity
import android.view.WindowManager
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.Switch
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

class MainActivity : AppCompatActivity() {

    private lateinit var broadcaster: BleBroadcaster
    private lateinit var bridgeServer: AdbBridgeServer

    private lateinit var bridgeStatusText: TextView
    private lateinit var txStatusText: TextView
    private lateinit var txLogText: TextView
    private lateinit var continuousSwitch: Switch
    private lateinit var robotSpinner: Spinner
    private lateinit var sirStateSpinner: Spinner
    private lateinit var zoneSpinner: Spinner

    private var seqNum: Int = 0
    private var runStartElapsedMs: Long = SystemClock.elapsedRealtime()
    private val logLines = ArrayDeque<String>()
    private val timeFmt = SimpleDateFormat("HH:mm:ss", Locale.US)

    private val permissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { results ->
        val allGranted = results.values.all { it }
        if (allGranted) {
            appendLog("Bluetooth Advertise permission granted.")
            updateBridgeBanner()
        } else {
            txStatusText.text = "Permission denied: enable Nearby Devices / Bluetooth in Settings."
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Keep USB-tethered phone awake while acting as the BLE transmitter
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        broadcaster = BleBroadcaster(this) { isBroadcasting, message ->
            txStatusText.text = message
            txStatusText.setBackgroundColor(
                if (isBroadcasting) Color.parseColor("#E3F2FD") else Color.parseColor("#F5F5F5")
            )
        }

        bridgeServer = AdbBridgeServer(broadcaster) { eventMsg ->
            runOnUiThread {
                appendLog(eventMsg)
                updateBridgeBanner()
            }
        }

        setContentView(buildUi())
        requestBlePermissionsIfNeeded()
        bridgeServer.start()
        updateBridgeBanner()
    }

    override fun onDestroy() {
        super.onDestroy()
        bridgeServer.stop()
        broadcaster.release()
    }

    private fun requestBlePermissionsIfNeeded() {
        val needed = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            if (ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_ADVERTISE)
                != PackageManager.PERMISSION_GRANTED
            ) {
                needed.add(Manifest.permission.BLUETOOTH_ADVERTISE)
            }
        }
        if (needed.isNotEmpty()) {
            permissionLauncher.launch(needed.toTypedArray())
        }
    }

    private fun hasAdvertisePermission(): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_ADVERTISE) ==
                PackageManager.PERMISSION_GRANTED
        } else {
            true
        }
    }

    private fun updateBridgeBanner() {
        val bt = if (broadcaster.isBluetoothEnabled()) "BT ON" else "BT OFF"
        val perm = if (hasAdvertisePermission()) "PERM OK" else "NO PERM"
        bridgeStatusText.text = "USB ADB Bridge: 127.0.0.1:${AdbBridgeServer.DEFAULT_PORT}  |  $bt  |  $perm"
    }

    private fun selectedDurationMs(): Long =
        if (continuousSwitch.isChecked) 0L else PybricksProtocol.DEFAULT_BROADCAST_DURATION_MS

    private fun elapsedSeconds(): Float {
        val ms = SystemClock.elapsedRealtime() - runStartElapsedMs
        return ((ms / 100L).toInt()) / 10.0f
    }

    private fun sendControlCommand(cmd: Int, label: String) {
        if (cmd == PybricksProtocol.CMD_START) {
            runStartElapsedMs = SystemClock.elapsedRealtime()
            seqNum = 0
        }
        val duration = selectedDurationMs()
        broadcaster.broadcastEncoded(
            channel = PybricksProtocol.CONTROL_CHANNEL,
            data = cmd,
            description = "$label (Ch 0 -> $cmd)",
            durationMs = duration,
        )
        appendLog("Phone UI -> $label (Ch 0 -> $cmd)")
    }

    private fun sendRobotEvent(eventType: PybricksProtocol.EventType, forcedSirState: String? = null) {
        val robotId = robotSpinner.selectedItemPosition + 1
        if (forcedSirState != null) {
            val idx = PybricksProtocol.SIR_STATES.indexOf(forcedSirState)
            if (idx >= 0) sirStateSpinner.setSelection(idx)
        }
        val sirState = forcedSirState ?: PybricksProtocol.SIR_STATES[sirStateSpinner.selectedItemPosition]
        val zone = PybricksProtocol.ZONES[zoneSpinner.selectedItemPosition]
        seqNum += 1
        val t = elapsedSeconds()

        val tuple = listOf<Any>(robotId, t, sirState, zone, seqNum, eventType.code)
        val desc = "Robot $robotId ${eventType.label} ($sirState, $zone, #$seqNum)"
        broadcaster.broadcastEncoded(
            channel = robotId,
            data = tuple,
            description = desc,
            durationMs = selectedDurationMs(),
        )
        appendLog("Phone UI -> $desc")
    }

    private fun sendStandbyHeartbeat() {
        val robotId = robotSpinner.selectedItemPosition + 1
        val sirState = PybricksProtocol.SIR_STATES[sirStateSpinner.selectedItemPosition]
        val tuple = listOf<Any>(PybricksProtocol.STANDBY_TAG, robotId, sirState)
        val desc = "Robot $robotId STANDBY ($sirState)"
        broadcaster.broadcastEncoded(
            channel = robotId,
            data = tuple,
            description = desc,
            durationMs = selectedDurationMs(),
        )
        appendLog("Phone UI -> $desc")
    }

    private fun appendLog(line: String) {
        val stamped = "[${timeFmt.format(Date())}] $line"
        logLines.addFirst(stamped)
        while (logLines.size > 30) {
            logLines.removeLast()
        }
        txLogText.text = logLines.joinToString("\n")
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    private fun sectionTitle(text: String): TextView = TextView(this).apply {
        this.text = text
        textSize = 15f
        setTypeface(typeface, Typeface.BOLD)
        setTextColor(Color.parseColor("#1A1A1A"))
        setPadding(0, dp(14), 0, dp(6))
    }

    private fun styledButton(label: String, bgHex: String, onClick: () -> Unit): Button =
        Button(this).apply {
            text = label
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor(bgHex))
            isAllCaps = false
            setOnClickListener { onClick() }
        }

    private fun buildUi(): ScrollView {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(20), dp(16), dp(24))
            setBackgroundColor(Color.WHITE)
        }

        // Header
        root.addView(TextView(this).apply {
            text = "LEGO SPIKE BLE Transmitter"
            textSize = 20f
            setTypeface(typeface, Typeface.BOLD)
            setTextColor(Color.parseColor("#111111"))
        })

        // Bridge status banner
        bridgeStatusText = TextView(this).apply {
            textSize = 12f
            typeface = Typeface.MONOSPACE
            setTextColor(Color.parseColor("#0D47A1"))
            setBackgroundColor(Color.parseColor("#E8F0FE"))
            setPadding(dp(10), dp(8), dp(10), dp(8))
        }
        root.addView(bridgeStatusText, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { topMargin = dp(8) })

        // Current TX status box
        txStatusText = TextView(this).apply {
            text = "Idle — ready to transmit from Laptop (ADB) or Phone UI."
            textSize = 12f
            typeface = Typeface.MONOSPACE
            setTextColor(Color.parseColor("#222222"))
            setBackgroundColor(Color.parseColor("#F5F5F5"))
            setPadding(dp(10), dp(10), dp(10), dp(10))
        }
        root.addView(txStatusText, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { topMargin = dp(8) })

        // Continuous mode + Stop TX row
        val modeRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        continuousSwitch = Switch(this).apply {
            text = "Continuous TX (off = 3.0s burst)  "
            isChecked = false
        }
        modeRow.addView(continuousSwitch, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        modeRow.addView(styledButton("Stop TX", "#546E7A") {
            broadcaster.stopBroadcast(silent = false)
            appendLog("Phone UI -> Stopped active TX")
        })
        root.addView(modeRow, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { topMargin = dp(8) })

        // Section 1: Channel 0 (START / STOP)
        root.addView(sectionTitle("Channel 0 — Experiment Control"))
        val ch0Row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        ch0Row.addView(
            styledButton("START (Ch 0 → 1)", "#2E7D32") {
                sendControlCommand(PybricksProtocol.CMD_START, "START")
            },
            LinearLayout.LayoutParams(0, dp(52), 1f).apply { marginEnd = dp(6) },
        )
        ch0Row.addView(
            styledButton("STOP (Ch 0 → 2)", "#C62828") {
                sendControlCommand(PybricksProtocol.CMD_STOP, "STOP")
            },
            LinearLayout.LayoutParams(0, dp(52), 1f).apply { marginStart = dp(6) },
        )
        root.addView(ch0Row)

        // Section 2: Robot SIR & Event Broadcasts (Channels 1..10)
        root.addView(sectionTitle("Channels 1..10 — Robot SIR & Event Broadcasts"))

        val pickerRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        robotSpinner = Spinner(this).apply {
            adapter = ArrayAdapter(
                this@MainActivity,
                android.R.layout.simple_spinner_dropdown_item,
                (1..PybricksProtocol.MAX_ROBOTS).map { "Robot $it (Ch $it)" },
            )
        }
        sirStateSpinner = Spinner(this).apply {
            adapter = ArrayAdapter(
                this@MainActivity,
                android.R.layout.simple_spinner_dropdown_item,
                listOf("S (Susceptible)", "I (Infected)", "R (Recovered)", "V (Vaccinated)"),
            )
        }
        zoneSpinner = Spinner(this).apply {
            adapter = ArrayAdapter(
                this@MainActivity,
                android.R.layout.simple_spinner_dropdown_item,
                PybricksProtocol.ZONES,
            )
        }
        pickerRow.addView(robotSpinner, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1.1f))
        pickerRow.addView(sirStateSpinner, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1.1f))
        pickerRow.addView(zoneSpinner, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 0.8f))
        root.addView(pickerRow)

        val sirRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        sirRow.addView(
            styledButton("Infection (I)", "#D84315") {
                sendRobotEvent(PybricksProtocol.EventType.INFECTION, forcedSirState = "I")
            },
            LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = dp(4) },
        )
        sirRow.addView(
            styledButton("Recovery (R)", "#1565C0") {
                sendRobotEvent(PybricksProtocol.EventType.RECOVERY, forcedSirState = "R")
            },
            LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginStart = dp(4) },
        )
        root.addView(sirRow, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { topMargin = dp(6) })

        val navRow = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        navRow.addView(
            styledButton("Zone Change", "#6A1B9A") {
                sendRobotEvent(PybricksProtocol.EventType.CHANGE_ZONE)
            },
            LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = dp(4) },
        )
        navRow.addView(
            styledButton("Sample", "#00695C") {
                sendRobotEvent(PybricksProtocol.EventType.SAMPLE)
            },
            LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginStart = dp(4)
                marginEnd = dp(4)
            },
        )
        navRow.addView(
            styledButton("Standby", "#EF6C00") {
                sendStandbyHeartbeat()
            },
            LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginStart = dp(4) },
        )
        root.addView(navRow, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { topMargin = dp(6) })

        // Section 3: Recent TX Log
        root.addView(sectionTitle("Recent Transmissions"))
        txLogText = TextView(this).apply {
            text = "(No packets transmitted yet)"
            textSize = 11f
            typeface = Typeface.MONOSPACE
            setTextColor(Color.parseColor("#333333"))
            setBackgroundColor(Color.parseColor("#FAFAFA"))
            setPadding(dp(10), dp(10), dp(10), dp(10))
        }
        root.addView(txLogText)

        return ScrollView(this).apply { addView(root) }
    }
}
