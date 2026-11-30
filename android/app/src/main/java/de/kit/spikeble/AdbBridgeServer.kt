package de.kit.spikeble

import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.ByteArrayOutputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Lightweight local HTTP server listening on `127.0.0.1:8765`.
 *
 * When the Android device is connected via USB, the laptop runs:
 *     adb forward tcp:8765 tcp:8765
 * and sends HTTP POST requests to `http://127.0.0.1:8765/broadcast` or `/stop`
 * so the phone emits the raw BLE Manufacturer Data advertisements on behalf of
 * macOS or Windows.
 */
class AdbBridgeServer(
    private val broadcaster: BleBroadcaster,
    private val port: Int = DEFAULT_PORT,
    private val onBridgeEvent: (String) -> Unit,
) {
    companion object {
        const val DEFAULT_PORT: Int = 8765
    }

    private val running = AtomicBoolean(false)
    private var serverSocket: ServerSocket? = null
    private var workerThread: Thread? = null

    fun start() {
        if (!running.compareAndSet(false, true)) return

        workerThread = Thread({
            try {
                val socket = ServerSocket(port, 8, InetAddress.getByName("127.0.0.1"))
                socket.reuseAddress = true
                serverSocket = socket
                onBridgeEvent("ADB USB bridge ready on 127.0.0.1:$port")

                while (running.get()) {
                    val client = try {
                        socket.accept()
                    } catch (_: Exception) {
                        break
                    }
                    try {
                        handleClient(client)
                    } catch (e: Exception) {
                        if (running.get()) {
                            onBridgeEvent("Bridge client error: ${e.message}")
                        }
                    }
                }
            } catch (e: Exception) {
                if (running.get()) {
                    onBridgeEvent("Bridge server error: ${e.message}")
                }
            }
        }, "AdbBridgeServer").apply {
            isDaemon = true
            start()
        }
    }

    fun stop() {
        running.set(false)
        try {
            serverSocket?.close()
        } catch (_: Exception) {
        }
        serverSocket = null
    }

    private fun handleClient(client: Socket) {
        client.use { sock ->
            sock.soTimeout = 5000
            val input = BufferedInputStream(sock.getInputStream())
            val requestBytes = readHttpRequest(input) ?: return
            val requestText = String(requestBytes, Charsets.UTF_8)

            val headerEnd = requestText.indexOf("\r\n\r\n")
            val headerPart = if (headerEnd >= 0) requestText.substring(0, headerEnd) else requestText
            val bodyPart = if (headerEnd >= 0) requestText.substring(headerEnd + 4) else ""

            val requestLine = headerPart.lineSequence().firstOrNull()?.trim() ?: return
            val parts = requestLine.split(" ")
            if (parts.size < 2) return
            val method = parts[0].uppercase()
            val path = parts[1].substringBefore("?")

            val (statusCode, responseJson) = when {
                method == "GET" && path == "/health" -> {
                    200 to JSONObject().apply {
                        put("ok", true)
                        put("bt_enabled", broadcaster.isBluetoothEnabled())
                        put("advertising_supported", broadcaster.isAdvertisingSupported())
                        put("port", port)
                    }
                }
                method == "POST" && path == "/broadcast" -> handleBroadcast(bodyPart)
                method == "POST" && path == "/stop" -> {
                    broadcaster.stopBroadcast(silent = false)
                    onBridgeEvent("Laptop ADB -> STOP active advertisement")
                    200 to JSONObject().apply {
                        put("ok", true)
                        put("message", "Broadcast stopped")
                    }
                }
                else -> {
                    404 to JSONObject().apply {
                        put("ok", false)
                        put("error", "Unknown endpoint: $method $path")
                    }
                }
            }

            writeHttpResponse(sock, statusCode, responseJson.toString())
        }
    }

    private fun handleBroadcast(body: String): Pair<Int, JSONObject> {
        val json = try {
            JSONObject(body)
        } catch (e: Exception) {
            return 400 to JSONObject().apply {
                put("ok", false)
                put("error", "Invalid JSON body: ${e.message}")
            }
        }

        val payloadHex = json.optString("payload_hex", "").trim()
        if (payloadHex.isEmpty()) {
            return 400 to JSONObject().apply {
                put("ok", false)
                put("error", "Missing 'payload_hex'")
            }
        }

        val payload = try {
            hexToBytes(payloadHex)
        } catch (e: Exception) {
            return 400 to JSONObject().apply {
                put("ok", false)
                put("error", "Invalid hex payload: ${e.message}")
            }
        }

        val companyId = json.optInt("company_id", PybricksProtocol.LEGO_COMPANY_ID)
        val durationMs = json.optLong("duration_ms", PybricksProtocol.DEFAULT_BROADCAST_DURATION_MS)
        val label = json.optString("label", "Laptop ADB")

        val latch = CountDownLatch(1)
        var startedOk = false
        var statusMsg = "Timed out waiting for BLE advertiser"

        broadcaster.broadcastRaw(
            payload = payload,
            companyId = companyId,
            description = "Laptop -> $label",
            durationMs = durationMs,
        ) { ok, msg ->
            startedOk = ok
            statusMsg = msg
            latch.countDown()
        }

        latch.await(3, TimeUnit.SECONDS)
        onBridgeEvent("Laptop ADB -> $label (${PybricksBleCodec.toHex(payload)})")

        val code = if (startedOk) 200 else 500
        return code to JSONObject().apply {
            put("ok", startedOk)
            put("message", statusMsg)
            put("payload_hex", payloadHex)
            put("duration_ms", durationMs)
        }
    }

    private fun readHttpRequest(input: BufferedInputStream): ByteArray? {
        val buffer = ByteArrayOutputStream()
        var contentLength = 0
        var headerEndIndex = -1
        val chunk = ByteArray(1024)

        while (true) {
            val read = input.read(chunk)
            if (read == -1) break
            buffer.write(chunk, 0, read)
            val data = buffer.toByteArray()

            if (headerEndIndex < 0) {
                headerEndIndex = findHeaderEnd(data)
                if (headerEndIndex >= 0) {
                    val headers = String(data, 0, headerEndIndex, Charsets.UTF_8)
                    for (line in headers.lineSequence()) {
                        if (line.lowercase().startsWith("content-length:")) {
                            contentLength = line.substringAfter(":").trim().toIntOrNull() ?: 0
                        }
                    }
                }
            }

            if (headerEndIndex >= 0) {
                val bodyReceived = data.size - (headerEndIndex + 4)
                if (bodyReceived >= contentLength) {
                    return data
                }
            }
        }
        return if (buffer.size() > 0) buffer.toByteArray() else null
    }

    private fun findHeaderEnd(data: ByteArray): Int {
        for (i in 0..data.size - 4) {
            if (data[i] == '\r'.code.toByte() &&
                data[i + 1] == '\n'.code.toByte() &&
                data[i + 2] == '\r'.code.toByte() &&
                data[i + 3] == '\n'.code.toByte()
            ) {
                return i
            }
        }
        return -1
    }

    private fun writeHttpResponse(socket: Socket, statusCode: Int, jsonBody: String) {
        val statusText = when (statusCode) {
            200 -> "OK"
            400 -> "Bad Request"
            404 -> "Not Found"
            else -> "Internal Server Error"
        }
        val bodyBytes = jsonBody.toByteArray(Charsets.UTF_8)
        val headers = buildString {
            append("HTTP/1.1 $statusCode $statusText\r\n")
            append("Content-Type: application/json\r\n")
            append("Content-Length: ${bodyBytes.size}\r\n")
            append("Connection: close\r\n\r\n")
        }
        val out = socket.getOutputStream()
        out.write(headers.toByteArray(Charsets.UTF_8))
        out.write(bodyBytes)
        out.flush()
    }

    private fun hexToBytes(hex: String): ByteArray {
        val clean = hex.replace(" ", "").replace(":", "").removePrefix("0x").removePrefix("0X")
        require(clean.length % 2 == 0) { "Hex string must have even length" }
        return ByteArray(clean.length / 2) { i ->
            clean.substring(i * 2, i * 2 + 2).toInt(16).toByte()
        }
    }
}
