package dev.splitframe

import android.content.Context
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.X509Certificate
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocketFactory
import javax.net.ssl.X509TrustManager

/**
 * Which PCs this tablet has paired with, and the protocol bits for pairing.
 *
 * Each PC has a self-signed certificate. The app accepts any certificate in the TLS handshake, then
 * looks up its SHA-256 fingerprint: a PC it paired with gets this tablet's secret for that PC; any other
 * PC gets a pairing request instead. So the secret only ever goes to the PC it came from.
 *
 * Pairing over Wi-Fi: the tablet commits to a random nonce (sends its hash), the PC answers with its own
 * nonce, the tablet reveals its nonce, and both show [code]. Someone in the middle would have a
 * different certificate, so the PC and the tablet would show different codes. The commitment stops
 * them from trying nonces until the codes match. Over USB the PC pairs at once.
 */
object Pairing {
    private const val PREFS = "pairing"
    private const val KEY_ID = "id"
    private const val SECRET = "secret:"  // + fingerprint
    private const val NAME = "name:"      // + fingerprint
    private val random = SecureRandom()

    /** This tablet's random id, made the first time it's needed. */
    fun tabletId(context: Context): String {
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        prefs.getString(KEY_ID, null)?.let { return it }
        val id = hex(randomBytes(16))
        prefs.edit().putString(KEY_ID, id).apply()
        return id
    }

    fun secret(context: Context, fingerprint: String): String? =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(SECRET + fingerprint, null)

    fun save(context: Context, fingerprint: String, secret: String, pcName: String) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString(SECRET + fingerprint, secret)
            .putString(NAME + fingerprint, pcName)
            .apply()
    }

    fun isPaired(context: Context, fingerprint: String?) = fingerprint != null && secret(context, fingerprint) != null

    /** Names of the PCs this tablet has paired with. */
    /** Updates a paired PC's name in the list (e.g. one paired over USB as "this PC"). */
    fun rename(context: Context, fingerprint: String, pcName: String) {
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        if (prefs.getString(SECRET + fingerprint, null) == null) return
        if (prefs.getString(NAME + fingerprint, null) != pcName) prefs.edit().putString(NAME + fingerprint, pcName).apply()
    }

    fun pairedNames(context: Context): List<String> =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).all
            .filterKeys { it.startsWith(NAME) }.values.map { it.toString() }.sorted()

    /** Forgets every PC. The tablet keeps its id; each PC pairs it again on the next connection. */
    fun forgetAll(context: Context) {
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val edit = prefs.edit()
        for (key in prefs.all.keys) if (key != KEY_ID) edit.remove(key)
        edit.apply()
    }

    fun randomBytes(n: Int) = ByteArray(n).also { random.nextBytes(it) }

    fun commitment(nonce: ByteArray) = hex(sha256("splitframe-commit-v1".toByteArray() + nonce))

    /** The 6 digits both screens show, as "123 456". Must match splitframe_security.pairing_code. */
    fun code(fingerprint: String, tabletId: String, tabletNonce: ByteArray, hostNonce: ByteArray): String {
        val digest = sha256("splitframe-pair-v1".toByteArray() + unhex(fingerprint) + tabletId.toByteArray() +
            tabletNonce + hostNonce)
        var n = 0L
        for (i in 0 until 8) n = (n shl 8) or (digest[i].toLong() and 0xFF)
        val number = java.lang.Long.remainderUnsigned(n, 1_000_000L).toInt()
        return String.format(java.util.Locale.ROOT, "%03d %03d", number / 1000, number % 1000)
    }

    fun fingerprint(cert: java.security.cert.Certificate) = hex(sha256(cert.encoded))

    /**
     * TLS that takes any certificate: there's no certificate authority for a PC on the home network.
     * The certificate is checked afterwards, against the fingerprint the tablet paired with.
     */
    val socketFactory: SSLSocketFactory by lazy {
        SSLContext.getInstance("TLS").apply { init(null, arrayOf(TrustAfterwards()), random) }.socketFactory
    }

    private fun sha256(data: ByteArray) = MessageDigest.getInstance("SHA-256").digest(data)

    fun hex(bytes: ByteArray) = bytes.joinToString("") { String.format(java.util.Locale.ROOT, "%02x", it) }

    fun unhex(s: String): ByteArray {
        require(s.length % 2 == 0 && s.all { it in '0'..'9' || it in 'a'..'f' }) { "Not hex" }
        return ByteArray(s.length / 2) { s.substring(2 * it, 2 * it + 2).toInt(16).toByte() }
    }

    // Lint warns about any custom trust manager. This one is deliberate: the fingerprint is the check.
    @android.annotation.SuppressLint("CustomX509TrustManager", "TrustAllX509TrustManager")
    private class TrustAfterwards : X509TrustManager {
        override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) =
            throw java.security.cert.CertificateException("The tablet is the client")

        override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
            if (chain.isEmpty()) throw java.security.cert.CertificateException("No certificate")
            // No CA check on purpose: StreamClient compares the fingerprint before sending anything.
        }

        override fun getAcceptedIssuers() = arrayOf<X509Certificate>()
    }
}
