package dev.splitframe

import android.content.Context
import android.net.ConnectivityManager
import android.os.Handler
import android.os.Looper
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.net.SocketTimeoutException

/**
 * Finds Splitframe hosts on the local network: broadcasts "SPLITFRAME?" over UDP and collects
 * the JSON replies. Results are delivered on the main thread.
 */
class HostDiscovery(private val context: Context) {

    /**
     * [appVersion]: versionCode of the app the PC hands out (0 if none), so we can offer updates.
     * [fingerprint]: the PC's certificate fingerprint, to show whether this tablet has paired with it.
     */
    data class Host(
        val name: String,
        val address: String,
        val port: Int,
        val appVersion: Long = 0,
        val appVersionName: String = "",
        val fingerprint: String? = null,
    )

    interface Listener {
        fun onHostFound(host: Host)
        fun onScanFinished(found: Int)
    }

    private val main = Handler(Looper.getMainLooper())
    @Volatile private var scanning: Thread? = null

    fun scan(listener: Listener, discoveryPort: Int = MainActivity.DEFAULT_PORT + 1) {
        stop()
        val thread = Thread({ run(listener, discoveryPort) }, "host-discovery")
        scanning = thread
        thread.start()
    }

    fun stop() {
        scanning?.interrupt()
        scanning = null
    }

    private fun run(listener: Listener, port: Int) {
        val me = Thread.currentThread()
        val found = LinkedHashMap<String, Host>()
        try {
            DatagramSocket().use { socket ->
                socket.broadcast = true
                socket.soTimeout = 250
                val query = QUERY.toByteArray()
                val targets = broadcastAddresses()
                val buf = ByteArray(1024)
                val end = System.currentTimeMillis() + SCAN_MS
                var nextSend = 0L
                while (System.currentTimeMillis() < end && scanning === me) {
                    // Re-send a few times: UDP broadcasts are easily dropped on Wi-Fi.
                    if (System.currentTimeMillis() >= nextSend) {
                        for (t in targets) {
                            try { socket.send(DatagramPacket(query, query.size, t, port)) } catch (_: Exception) {}
                        }
                        nextSend = System.currentTimeMillis() + RESEND_MS
                    }
                    val packet = DatagramPacket(buf, buf.size)
                    try {
                        socket.receive(packet)
                    } catch (_: SocketTimeoutException) {
                        continue
                    }
                    val host = parse(packet) ?: continue
                    if (found.put(host.address, host) == null) {
                        main.post { if (scanning === me) listener.onHostFound(host) }
                    }
                }
            }
        } catch (_: Exception) {
            // No network: report what we have.
        }
        main.post { if (scanning === me) { scanning = null; listener.onScanFinished(found.size) } }
    }

    private fun parse(packet: DatagramPacket): Host? {
        return try {
            val json = JSONObject(String(packet.data, 0, packet.length))
            val address = packet.address.hostAddress ?: return null
            if (json.optString("service") != "splitframe") return null
            Host(
                name = json.optString("name").ifEmpty { address },
                address = address,
                port = json.optInt("port", MainActivity.DEFAULT_PORT),
                appVersion = json.optLong("app", 0),
                appVersionName = json.optString("app_version"),
                fingerprint = json.optString("fp").ifEmpty { null },
            )
        } catch (_: Exception) {
            null
        }
    }

    /** 255.255.255.255 plus each network's directed broadcast (e.g. 192.168.1.255), which some routers prefer. */
    private fun broadcastAddresses(): List<InetAddress> {
        val result = linkedSetOf<InetAddress>(InetAddress.getByName("255.255.255.255"))
        val cm = context.getSystemService(ConnectivityManager::class.java)
        @Suppress("DEPRECATION")
        val networks = cm?.allNetworks ?: emptyArray()
        for (network in networks) {
            val props = cm?.getLinkProperties(network) ?: continue
            for (la in props.linkAddresses) {
                val addr = la.address as? Inet4Address ?: continue
                if (addr.isLoopbackAddress) continue
                val prefix = la.prefixLength
                if (prefix !in 1..30) continue
                val ip = addr.address.fold(0) { acc, b -> (acc shl 8) or (b.toInt() and 0xFF) }
                val bcast = ip or (-1 ushr prefix)
                result += InetAddress.getByAddress(byteArrayOf(
                    (bcast ushr 24).toByte(), (bcast ushr 16).toByte(), (bcast ushr 8).toByte(), bcast.toByte()))
            }
        }
        return result.toList()
    }

    companion object {
        private const val QUERY = "SPLITFRAME?"
        private const val SCAN_MS = 2500L
        private const val RESEND_MS = 800L
    }
}
