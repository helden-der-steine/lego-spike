package de.kit.spikeble

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Test

class PybricksBleCodecTest {

    @Test
    fun encodeStartCommandMatchesPython() {
        // Python: encode_pybricks_payload(0, 1) -> bytes([0x00, 0x00, 0x61, 0x01])
        val payload = PybricksBleCodec.encode(PybricksProtocol.CONTROL_CHANNEL, PybricksProtocol.CMD_START)
        assertArrayEquals(byteArrayOf(0x00, 0x00, 0x61, 0x01), payload)

        val decoded = PybricksBleCodec.decode(payload)
        assertNotNull(decoded)
        assertEquals(0, decoded!!.channel)
        assertEquals(listOf(1), decoded.values)
    }

    @Test
    fun encodeStopCommandMatchesPython() {
        // Python: encode_pybricks_payload(0, 2) -> bytes([0x00, 0x00, 0x61, 0x02])
        val payload = PybricksBleCodec.encode(PybricksProtocol.CONTROL_CHANNEL, PybricksProtocol.CMD_STOP)
        assertArrayEquals(byteArrayOf(0x00, 0x00, 0x61, 0x02), payload)

        val decoded = PybricksBleCodec.decode(payload)
        assertNotNull(decoded)
        assertEquals(0, decoded!!.channel)
        assertEquals(listOf(2), decoded.values)
    }

    @Test
    fun encodeStandbyHeartbeatRoundTrip() {
        val payload = PybricksBleCodec.encode(2, listOf("STANDBY", 2, "I"))
        val decoded = PybricksBleCodec.decode(payload)
        assertNotNull(decoded)
        assertEquals(2, decoded!!.channel)
        assertEquals(listOf("STANDBY", 2, "I"), decoded.values)
    }

    @Test
    fun encodeTelemetryInfectionEventRoundTrip() {
        val payload = PybricksBleCodec.encode(
            3,
            listOf(3, 12.5f, "I", "Yellow", 7, "I"),
        )
        // Must fit within 26-byte Pybricks BLE payload limit
        assert(payload.size <= 26)
        val decoded = PybricksBleCodec.decode(payload)
        assertNotNull(decoded)
        assertEquals(3, decoded!!.channel)
        assertEquals(listOf(3, 12.5f, "I", "Yellow", 7, "I"), decoded.values)
    }
}
