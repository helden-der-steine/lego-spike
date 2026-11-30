package de.kit.spikeble

import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.roundToInt

/**
 * Pybricks BLE Broadcast/Observe payload encoder and decoder.
 *
 * Matches `src/host/ble_codec.py`, `src/shared/protocol.py`, and `src/shared/enums.py`
 * byte-for-byte for LEGO Manufacturer Specific Data (Company ID 0x0397).
 */
object PybricksProtocol {
    const val LEGO_COMPANY_ID: Int = 0x0397
    const val CONTROL_CHANNEL: Int = 0
    const val MAX_ROBOTS: Int = 10
    const val DEFAULT_BROADCAST_DURATION_MS: Long = 1800L

    // Channel 0 control commands (shared/enums.py: ControlCommand)
    const val CMD_START: Int = 1
    const val CMD_STOP: Int = 2

    // Standby heartbeat tag (shared/protocol.py: STANDBY_TAG)
    const val STANDBY_TAG: String = "STANDBY"

    // SIR states (shared/enums.py: SIRState)
    val SIR_STATES = listOf("S", "I", "R", "V")

    // Arena zones (shared/enums.py: Zone)
    val ZONES = listOf("Yellow", "Blue", "Green", "Red", "0")

    // Compact 1-char BLE event codes (shared/enums.py: EventCode)
    enum class EventType(val code: String, val label: String) {
        SAMPLE("S", "Sample"),
        START("A", "Start"),
        CHANGE_ZONE("Z", "change_zone"),
        INFECTION("I", "Infection"),
        RECOVERY("R", "Recovery");

        companion object {
            fun fromCode(code: String): String =
                entries.firstOrNull { it.code == code }?.label ?: "Sample"
        }
    }
}

object PybricksBleCodec {
    private const val MAX_CHANNEL = 255
    private const val MAX_PAYLOAD_BYTES = 26
    private const val MAX_VARLEN_BYTES = 31

    private const val TYPE_SHIFT = 5
    private const val LENGTH_MASK = 0x1F

    private const val TYPE_SINGLE_OBJECT = 0
    private const val TYPE_TRUE = 1
    private const val TYPE_FALSE = 2
    private const val TYPE_INT = 3
    private const val TYPE_FLOAT = 4
    private const val TYPE_STR = 5
    private const val TYPE_BYTES = 6

    private const val SINGLE_OBJECT_HEADER = (TYPE_SINGLE_OBJECT shl TYPE_SHIFT) or 0

    data class DecodedPacket(
        val channel: Int,
        val values: List<Any>,
    )

    private fun makeHeader(type: Int, length: Int): Int = (type shl TYPE_SHIFT) or length

    private fun encodeSingleValue(value: Any, out: ByteArrayOutputStream) {
        when (value) {
            is Boolean -> {
                val type = if (value) TYPE_TRUE else TYPE_FALSE
                out.write(makeHeader(type, 0))
            }
            is Int -> {
                when (value) {
                    in Byte.MIN_VALUE..Byte.MAX_VALUE -> {
                        out.write(makeHeader(TYPE_INT, 1))
                        out.write(value and 0xFF)
                    }
                    in Short.MIN_VALUE..Short.MAX_VALUE -> {
                        out.write(makeHeader(TYPE_INT, 2))
                        val buf = ByteBuffer.allocate(2).order(ByteOrder.LITTLE_ENDIAN)
                        buf.putShort(value.toShort())
                        out.write(buf.array())
                    }
                    else -> {
                        out.write(makeHeader(TYPE_INT, 4))
                        val buf = ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN)
                        buf.putInt(value)
                        out.write(buf.array())
                    }
                }
            }
            is Float -> {
                out.write(makeHeader(TYPE_FLOAT, 4))
                val buf = ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN)
                buf.putFloat(value)
                out.write(buf.array())
            }
            is Double -> {
                encodeSingleValue(value.toFloat(), out)
            }
            is String -> {
                val raw = value.toByteArray(Charsets.UTF_8)
                val len = minOf(raw.size, MAX_VARLEN_BYTES)
                out.write(makeHeader(TYPE_STR, len))
                out.write(raw, 0, len)
            }
            is ByteArray -> {
                val len = minOf(value.size, MAX_VARLEN_BYTES)
                out.write(makeHeader(TYPE_BYTES, len))
                out.write(value, 0, len)
            }
            else -> throw IllegalArgumentException("Unsupported Pybricks value type: ${value::class.java.simpleName}")
        }
    }

    /**
     * Encodes a channel (0..255) and a scalar value or List of values into raw
     * Manufacturer Specific Data bytes for Company ID 0x0397.
     */
    fun encode(channel: Int, data: Any): ByteArray {
        require(channel in 0..MAX_CHANNEL) { "Channel must be between 0 and $MAX_CHANNEL" }

        val out = ByteArrayOutputStream()
        out.write(channel)

        if (data is List<*>) {
            for (item in data) {
                requireNotNull(item) { "Pybricks broadcast tuple items cannot be null" }
                encodeSingleValue(item, out)
            }
        } else {
            out.write(SINGLE_OBJECT_HEADER)
            encodeSingleValue(data, out)
        }

        val result = out.toByteArray()
        require(result.size <= MAX_PAYLOAD_BYTES) {
            "Encoded Pybricks payload exceeds $MAX_PAYLOAD_BYTES bytes (${result.size} bytes)"
        }
        return result
    }

    /**
     * Decodes raw Manufacturer Specific Data bytes from Company ID 0x0397.
     */
    fun decode(data: ByteArray): DecodedPacket? {
        if (data.isEmpty()) return null

        val channel = data[0].toInt() and 0xFF
        var index = 1
        val values = mutableListOf<Any>()

        while (index < data.size) {
            val header = data[index].toInt() and 0xFF
            index++

            val valType = header ushr TYPE_SHIFT
            val length = header and LENGTH_MASK

            if (index + length > data.size) break

            val slice = data.copyOfRange(index, index + length)
            index += length

            when (valType) {
                TYPE_SINGLE_OBJECT -> continue
                TYPE_TRUE -> values.add(true)
                TYPE_FALSE -> values.add(false)
                TYPE_INT -> values.add(decodeInt(slice))
                TYPE_FLOAT -> {
                    if (slice.size == 4) {
                        val raw = ByteBuffer.wrap(slice).order(ByteOrder.LITTLE_ENDIAN).float
                        val rounded = (raw * 100.0f).roundToInt() / 100.0f
                        values.add(rounded)
                    }
                }
                TYPE_STR -> values.add(String(slice, Charsets.UTF_8))
                TYPE_BYTES -> values.add(slice)
            }
        }

        return DecodedPacket(channel, values)
    }

    private fun decodeInt(raw: ByteArray): Int = when (raw.size) {
        1 -> raw[0].toInt()
        2 -> ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN).short.toInt()
        4 -> ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN).int
        else -> 0
    }

    fun toHex(bytes: ByteArray): String =
        bytes.joinToString(" ") { "%02X".format(it) }
}
