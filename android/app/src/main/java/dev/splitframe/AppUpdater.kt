package dev.splitframe

import android.annotation.SuppressLint
import android.app.Activity
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageInstaller
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.security.MessageDigest

/**
 * Updates the app from a PC on Wi-Fi: downloads the PC's copy, checks it, and hands it to Android's
 * package installer.
 *
 * The download is plain HTTP, so anyone on the network could change it on the way. What makes it safe is
 * the check: the new app must be signed with the same key as this one, which only Splitframe's developer
 * has. Android checks that too when it installs an update; checking first means a changed file is turned
 * down with a clear reason, instead of Android's "App not installed", which people answer by uninstalling
 * the old app (and then nothing stops the changed one).
 */
class AppUpdater(private val activity: Activity, private val onState: (String) -> Unit) {

    private val main = Handler(Looper.getMainLooper())
    @Volatile private var busy = false

    /** The update from the PC at [host]:[port]. Reports progress, and the outcome, through onState, as text for the update button. */
    fun start(host: String, port: Int) {
        if (busy) return
        val pm = activity.packageManager
        if (!pm.canRequestPackageInstalls()) {
            // Once: Android asks the user to let Splitframe install apps.
            onState("Allow Splitframe to install apps, then come back and tap here again.")
            activity.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:${activity.packageName}")))
            return
        }
        busy = true
        current = this
        onState("Downloading the update…")
        Thread({
            val file = File(activity.cacheDir, "update.apk")
            try {
                download(host, port, file)
                main.post { onState("Checking the update…") }
                val problem = check(file)
                if (problem != null) {
                    file.delete()
                    finish(problem)
                    return@Thread
                }
                install(file)
            } catch (e: IOException) {
                file.delete()
                finish("The download stopped (${e.message ?: "connection lost"}). Tap to try again.")
            } catch (e: Exception) { // e.g. Android refusing the install session: report it, don't crash
                file.delete()
                finish("The update didn't work (${e.message ?: e.javaClass.simpleName}). Tap to try again.")
            }
        }, "app-update").start()
    }

    /** Call from the activity's onDestroy. */
    fun close() {
        if (current === this) current = null
    }

    private fun finish(text: String) {
        busy = false
        main.post { onState(text) }
    }

    /** GET /Splitframe.apk over a plain socket: the PC answers any *.apk path with its app. */
    private fun download(host: String, port: Int, file: File) {
        Socket().use { socket ->
            socket.connect(InetSocketAddress(host, port), 5000)
            socket.soTimeout = 15000
            socket.getOutputStream().write(
                "GET /Splitframe.apk HTTP/1.0\r\nHost: $host\r\nUser-Agent: Splitframe\r\n\r\n".toByteArray())
            val input = socket.getInputStream().buffered()
            val status = readLine(input)
            if (status.split(" ").getOrNull(1) != "200") throw IOException("the PC answered: $status")
            var length = -1L
            while (true) {
                val line = readLine(input)
                if (line.isEmpty()) break
                val (name, value) = line.split(":", limit = 2).map { it.trim() } + listOf("")
                if (name.equals("Content-Length", true)) length = value.toLongOrNull() ?: -1
            }
            if (length <= 0 || length > MAX_SIZE) throw IOException("unexpected size $length")
            file.outputStream().use { out ->
                val buffer = ByteArray(65536)
                var done = 0L
                var shown = -1
                while (done < length) {
                    val n = input.read(buffer, 0, minOf(buffer.size.toLong(), length - done).toInt())
                    if (n < 0) throw IOException("the PC stopped sending")
                    out.write(buffer, 0, n)
                    done += n
                    val percent = (done * 100 / length).toInt()
                    if (percent / 10 != shown / 10) {
                        shown = percent
                        main.post { onState("Downloading the update… $percent%") }
                    }
                }
            }
        }
    }

    private fun readLine(input: InputStream): String {
        val line = StringBuilder()
        while (true) {
            val c = input.read()
            if (c < 0) throw IOException("the PC closed the connection")
            if (c == '\n'.code) return line.toString().trimEnd('\r')
            if (line.length > 8192) throw IOException("bad answer")
            line.append(c.toChar())
        }
    }

    /** Null if [file] is a newer Splitframe signed like this one, otherwise why it isn't. */
    private fun check(file: File): String? {
        val pm = activity.packageManager
        val flags = if (Build.VERSION.SDK_INT >= 28) PackageManager.GET_SIGNING_CERTIFICATES
        else @Suppress("DEPRECATION") PackageManager.GET_SIGNATURES
        val update = pm.getPackageArchiveInfo(file.path, flags)
            ?: return "The PC's file isn't an app that Android can read, so it wasn't installed. Tap to try again."
        val installed = pm.getPackageInfo(activity.packageName, flags)
        if (update.packageName != installed.packageName) {
            return "The PC's file is a different app (${update.packageName}), so it wasn't installed."
        }
        if (versionCode(update) <= versionCode(installed)) {
            return "The PC's app (${update.versionName}) isn't newer than this one, so it wasn't installed."
        }
        return when (sameSigner(update, installed)) {
            false -> "The update isn't signed with the same key as this app, so it wasn't installed. " +
                "It may have been changed on its way over the network. Update over USB instead, or with the app " +
                "from Splitframe's release page on GitHub. Don't uninstall this app to make it fit."
            else -> null // true, or Android 8 (see sameSigner): Android's own check on install decides
        }
    }

    private fun install(file: File) {
        main.post { onState("Installing…") }
        val installer = activity.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
            setAppPackageName(activity.packageName)
        }
        val id = installer.createSession(params)
        installer.openSession(id).use { session ->
            session.openWrite("splitframe.apk", 0, file.length()).use { out ->
                file.inputStream().use { it.copyTo(out) }
                session.fsync(out)
            }
            file.delete()
            // To StatusReceiver, which isn't exported: only Android's installer, holding this PendingIntent,
            // can reach it. (A receiver other apps could reach could be sent a fake "confirm" intent to open.)
            val status = Intent(activity, StatusReceiver::class.java)
            val mutable = if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0
            val pending = PendingIntent.getBroadcast(activity, id, status,
                PendingIntent.FLAG_UPDATE_CURRENT or mutable) // the installer adds the outcome as extras
            session.commit(pending.intentSender)
        }
    }

    /** The installer's answer: ask the user to confirm, or how it went. */
    private fun onStatus(intent: Intent) {
        when (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                @Suppress("DEPRECATION")
                val confirm = intent.getParcelableExtra<Intent>(Intent.EXTRA_INTENT) ?: return
                onState("Tap Update in Android's window to install it.")
                activity.startActivity(confirm)
            }
            PackageInstaller.STATUS_SUCCESS -> finish("Updated.") // Android restarts the app
            PackageInstaller.STATUS_FAILURE_ABORTED -> finish("The update was cancelled. Tap to try again.")
            else -> {
                val why = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE) ?: "no reason given"
                finish("Android didn't install the update ($why).")
            }
        }
    }

    /** Declared in the GitHub build's manifest, not exported. */
    class StatusReceiver : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            val updater = current
            if (updater != null) {
                updater.onStatus(intent)
                return
            }
            // The screen that started it is gone (e.g. turned, so it was made again) but the install went on:
            // still show Android's confirm window, or the update would silently stall.
            val status = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)
            if (status != PackageInstaller.STATUS_PENDING_USER_ACTION) return
            @Suppress("DEPRECATION")
            val confirm = intent.getParcelableExtra<Intent>(Intent.EXTRA_INTENT) ?: return
            try {
                context.startActivity(confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            } catch (_: RuntimeException) {
            }
        }
    }

    companion object {
        // The screen's updater, for StatusReceiver. Cleared in close(), from the activity's onDestroy.
        @SuppressLint("StaticFieldLeak")
        @Volatile private var current: AppUpdater? = null
        private const val MAX_SIZE = 200L * 1024 * 1024

        fun versionCode(info: PackageInfo): Long =
            if (Build.VERSION.SDK_INT >= 28) info.longVersionCode else @Suppress("DEPRECATION") info.versionCode.toLong()

        /**
         * Whether [update] is signed by [installed]'s key (or a key it rotated to). Null where that can't be
         * read: Android 8 reads an archive's signature only from the old JAR scheme, which these apps don't use.
         */
        fun sameSigner(update: PackageInfo, installed: PackageInfo): Boolean? {
            if (Build.VERSION.SDK_INT < 28) return null
            val mine = installed.signingInfo?.let {
                if (it.hasMultipleSigners()) it.apkContentsSigners else it.signingCertificateHistory
            }?.map { digest(it.toByteArray()) } ?: return false
            val theirs = update.signingInfo ?: return false
            return if (theirs.hasMultipleSigners()) {
                theirs.apkContentsSigners.map { digest(it.toByteArray()) }.toSet() == mine.toSet()
            } else {
                // A single signer: the update's key history must include this app's current key.
                theirs.signingCertificateHistory.any { digest(it.toByteArray()) == mine.last() }
            }
        }

        fun digest(bytes: ByteArray): String =
            MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }
    }
}
