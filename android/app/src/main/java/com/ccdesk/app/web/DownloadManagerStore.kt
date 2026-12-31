package com.ccdesk.app.web

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.ccdesk.app.R
import com.ccdesk.app.tunnel.MiniJson
import com.ccdesk.app.ui.DownloadsActivity
import java.io.File
import java.util.Locale
import java.util.UUID
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import javax.net.ssl.KeyManager

enum class DownloadStatus {
    RUNNING,
    COMPLETED,
    FAILED,
    CANCELED
}

data class DownloadTask(
    val id: String,
    val fileName: String,
    val mimeType: String,
    val status: DownloadStatus,
    val bytesDownloaded: Long,
    val totalBytes: Long,
    val contentUri: String? = null,
    val errorMessage: String? = null,
    val createdAt: Long = System.currentTimeMillis(),
    val updatedAt: Long = System.currentTimeMillis(),
    val notificationId: Int = 0,
    val canRetry: Boolean = false
) {
    fun progressPercent(): Int {
        if (status == DownloadStatus.COMPLETED) return 100
        if (totalBytes <= 0L) return -1
        return ((bytesDownloaded * 100L) / totalBytes).toInt().coerceIn(0, 100)
    }
}

/**
 * Manages active and historical CCDesk file downloads:
 * - Posts real-time Android notification bar progress + completion/failure notifications
 * - Supports cancellation from notification or DownloadsActivity
 * - Supports retrying failed tunnel downloads in the current session
 * - Persists download history in app no-backup storage (`downloads_history.json`)
 */
class DownloadManagerStore(
    private val context: Context,
    private val historyFile: File = File(context.noBackupFilesDir, "downloads_history.json")
) {
    private data class RetrySpec(
        val url: String,
        val userAgent: String,
        val contentDisposition: String?,
        val mimeType: String?
    )

    private val lock = Any()
    private val mainHandler = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArrayList<(List<DownloadTask>) -> Unit>()
    private val tasks = ArrayList<DownloadTask>()
    private val cancelFlags = HashMap<String, AtomicBoolean>()
    private val retrySpecs = HashMap<String, RetrySpec>()
    private val lastNotifyAt = HashMap<String, Long>()
    private val nextNotifId = AtomicInteger(3000)

    private val executor = Executors.newFixedThreadPool(3) { r ->
        Thread(r, "ccdesk-dl").apply { isDaemon = true }
    }

    init {
        ensureNotificationChannel()
        loadHistory()
    }

    fun addListener(listener: (List<DownloadTask>) -> Unit) {
        listeners.add(listener)
        val snap = tasksSnapshot()
        mainHandler.post { listener(snap) }
    }

    fun removeListener(listener: (List<DownloadTask>) -> Unit) {
        listeners.remove(listener)
    }

    fun tasksSnapshot(): List<DownloadTask> = synchronized(lock) {
        tasks.toList()
    }

    fun activeCount(): Int = synchronized(lock) {
        tasks.count { it.status == DownloadStatus.RUNNING }
    }

    fun totalCount(): Int = synchronized(lock) {
        tasks.size
    }

    fun startTunnelDownload(
        url: String,
        allowedPort: Int,
        expectedAppFingerprint: String,
        keyManagers: Array<KeyManager>,
        userAgent: String,
        contentDisposition: String?,
        mimeType: String?,
        onFinished: ((DownloadTask) -> Unit)? = null
    ): DownloadTask {
        val initialName = TunnelDownloader.resolveFileName(url, contentDisposition, mimeType)
        val initialMime = mimeType?.takeIf { it.isNotBlank() } ?: "application/octet-stream"
        val now = System.currentTimeMillis()
        val task = DownloadTask(
            id = UUID.randomUUID().toString(),
            fileName = initialName,
            mimeType = initialMime,
            status = DownloadStatus.RUNNING,
            bytesDownloaded = 0L,
            totalBytes = -1L,
            createdAt = now,
            updatedAt = now,
            notificationId = nextNotifId.incrementAndGet(),
            canRetry = true
        )
        val cancelFlag = AtomicBoolean(false)
        synchronized(lock) {
            tasks.add(0, task)
            trimHistoryLocked()
            cancelFlags[task.id] = cancelFlag
            retrySpecs[task.id] = RetrySpec(url, userAgent, contentDisposition, mimeType)
            saveHistoryLocked()
        }
        postNotification(task, force = true)
        notifyListeners()
        launchTunnelWorker(
            taskId = task.id,
            spec = RetrySpec(url, userAgent, contentDisposition, mimeType),
            cancelFlag = cancelFlag,
            allowedPort = allowedPort,
            expectedAppFingerprint = expectedAppFingerprint,
            keyManagers = keyManagers,
            onFinished = onFinished
        )
        return task
    }

    fun retry(
        taskId: String,
        allowedPort: Int,
        expectedAppFingerprint: String,
        keyManagers: Array<KeyManager>,
        onFinished: ((DownloadTask) -> Unit)? = null
    ): Boolean {
        val spec: RetrySpec
        val cancelFlag = AtomicBoolean(false)
        val updated: DownloadTask
        synchronized(lock) {
            spec = retrySpecs[taskId] ?: return false
            val idx = tasks.indexOfFirst { it.id == taskId }
            if (idx < 0) return false
            val cur = tasks[idx]
            if (cur.status == DownloadStatus.RUNNING) return false
            updated = cur.copy(
                status = DownloadStatus.RUNNING,
                bytesDownloaded = 0L,
                totalBytes = -1L,
                errorMessage = null,
                updatedAt = System.currentTimeMillis(),
                notificationId = if (cur.notificationId > 0) cur.notificationId else nextNotifId.incrementAndGet(),
                canRetry = true
            )
            tasks.removeAt(idx)
            tasks.add(0, updated)
            cancelFlags[taskId] = cancelFlag
            saveHistoryLocked()
        }
        postNotification(updated, force = true)
        notifyListeners()
        launchTunnelWorker(
            taskId = taskId,
            spec = spec,
            cancelFlag = cancelFlag,
            allowedPort = allowedPort,
            expectedAppFingerprint = expectedAppFingerprint,
            keyManagers = keyManagers,
            onFinished = onFinished
        )
        return true
    }

    fun saveBlobDownload(
        name: String,
        mimeType: String,
        bytes: ByteArray,
        onFinished: ((DownloadTask) -> Unit)? = null
    ) {
        val cleanName = name.replace(Regex("[/\\\\:*?\"<>|\\x00-\\x1f]"), "_").trim().ifEmpty { "export.md" }
        val safeMime = mimeType.ifBlank { "text/markdown" }
        val now = System.currentTimeMillis()
        val task = DownloadTask(
            id = UUID.randomUUID().toString(),
            fileName = cleanName,
            mimeType = safeMime,
            status = DownloadStatus.RUNNING,
            bytesDownloaded = 0L,
            totalBytes = bytes.size.toLong(),
            createdAt = now,
            updatedAt = now,
            notificationId = nextNotifId.incrementAndGet(),
            canRetry = false
        )
        synchronized(lock) {
            tasks.add(0, task)
            trimHistoryLocked()
            saveHistoryLocked()
        }
        postNotification(task, force = true)
        notifyListeners()

        executor.execute {
            val res = TunnelDownloader.saveBytesToDownloads(context, cleanName, safeMime, bytes)
            val finalTask = applyResult(task.id, res)
            if (finalTask != null && onFinished != null) {
                mainHandler.post { onFinished(finalTask) }
            }
        }
    }

    fun cancel(taskId: String) {
        val updated: DownloadTask?
        synchronized(lock) {
            cancelFlags[taskId]?.set(true)
            val idx = tasks.indexOfFirst { it.id == taskId }
            if (idx < 0) return
            val cur = tasks[idx]
            if (cur.status != DownloadStatus.RUNNING) return
            updated = cur.copy(
                status = DownloadStatus.CANCELED,
                errorMessage = "已取消",
                updatedAt = System.currentTimeMillis()
            )
            tasks[idx] = updated
            saveHistoryLocked()
        }
        if (updated != null) {
            postNotification(updated, force = true)
            notifyListeners()
        }
    }

    fun removeRecord(taskId: String, deleteFile: Boolean) {
        val removed: DownloadTask?
        synchronized(lock) {
            cancelFlags.remove(taskId)?.set(true)
            retrySpecs.remove(taskId)
            lastNotifyAt.remove(taskId)
            val idx = tasks.indexOfFirst { it.id == taskId }
            if (idx < 0) return
            removed = tasks.removeAt(idx)
            saveHistoryLocked()
        }
        if (removed != null) {
            cancelNotification(removed.notificationId)
            if (deleteFile && !removed.contentUri.isNullOrBlank()) {
                try {
                    context.contentResolver.delete(Uri.parse(removed.contentUri), null, null)
                } catch (_: Exception) {
                }
            }
            notifyListeners()
        }
    }

    fun clearFinished() {
        val clearedNotifs = ArrayList<Int>()
        synchronized(lock) {
            val it = tasks.iterator()
            while (it.hasNext()) {
                val t = it.next()
                if (t.status != DownloadStatus.RUNNING) {
                    if (t.notificationId > 0) clearedNotifs.add(t.notificationId)
                    retrySpecs.remove(t.id)
                    lastNotifyAt.remove(t.id)
                    it.remove()
                }
            }
            saveHistoryLocked()
        }
        for (nid in clearedNotifs) {
            cancelNotification(nid)
        }
        notifyListeners()
    }

    fun clearAllHistory() {
        val notifIds = ArrayList<Int>()
        synchronized(lock) {
            for (flag in cancelFlags.values) flag.set(true)
            cancelFlags.clear()
            retrySpecs.clear()
            lastNotifyAt.clear()
            for (t in tasks) if (t.notificationId > 0) notifIds.add(t.notificationId)
            tasks.clear()
            saveHistoryLocked()
        }
        for (nid in notifIds) {
            cancelNotification(nid)
        }
        notifyListeners()
    }

    private fun launchTunnelWorker(
        taskId: String,
        spec: RetrySpec,
        cancelFlag: AtomicBoolean,
        allowedPort: Int,
        expectedAppFingerprint: String,
        keyManagers: Array<KeyManager>,
        onFinished: ((DownloadTask) -> Unit)?
    ) {
        executor.execute {
            val res = TunnelDownloader.downloadFromTunnel(
                context = context,
                url = spec.url,
                allowedPort = allowedPort,
                expectedAppFingerprint = expectedAppFingerprint,
                keyManagers = keyManagers,
                userAgent = spec.userAgent,
                contentDisposition = spec.contentDisposition,
                mimeType = spec.mimeType,
                onMeta = { name, mime, total ->
                    updateTask(taskId) { cur ->
                        if (cur.status != DownloadStatus.RUNNING) cur
                        else cur.copy(
                            fileName = name,
                            mimeType = mime,
                            totalBytes = total,
                            updatedAt = System.currentTimeMillis()
                        )
                    }?.let { postNotification(it, force = true) }
                },
                onProgress = { downloaded, total ->
                    updateTask(taskId) { cur ->
                        if (cur.status != DownloadStatus.RUNNING) cur
                        else cur.copy(
                            bytesDownloaded = downloaded,
                            totalBytes = if (total > 0L) total else cur.totalBytes,
                            updatedAt = System.currentTimeMillis()
                        )
                    }?.let { postNotification(it, force = false) }
                },
                isCancelled = { cancelFlag.get() }
            )
            val finalTask = applyResult(taskId, res)
            if (finalTask != null && onFinished != null) {
                mainHandler.post { onFinished(finalTask) }
            }
        }
    }

    private fun updateTask(taskId: String, transform: (DownloadTask) -> DownloadTask): DownloadTask? {
        val updated: DownloadTask?
        synchronized(lock) {
            val idx = tasks.indexOfFirst { it.id == taskId }
            if (idx < 0) return null
            val next = transform(tasks[idx])
            if (next == tasks[idx]) return null
            tasks[idx] = next
            updated = next
        }
        notifyListeners()
        return updated
    }

    private fun applyResult(taskId: String, res: TunnelDownloader.SaveResult): DownloadTask? {
        val finalTask: DownloadTask?
        synchronized(lock) {
            cancelFlags.remove(taskId)
            val idx = tasks.indexOfFirst { it.id == taskId }
            if (idx < 0) return null
            val cur = tasks[idx]
            val now = System.currentTimeMillis()
            finalTask = when (res) {
                is TunnelDownloader.SaveResult.SavedToDownloads -> {
                    retrySpecs.remove(taskId)
                    cur.copy(
                        fileName = res.displayName,
                        mimeType = res.mimeType,
                        status = DownloadStatus.COMPLETED,
                        bytesDownloaded = res.totalBytes,
                        totalBytes = res.totalBytes,
                        contentUri = res.contentUri,
                        errorMessage = null,
                        updatedAt = now,
                        canRetry = false
                    )
                }
                TunnelDownloader.SaveResult.Cancelled -> cur.copy(
                    status = DownloadStatus.CANCELED,
                    errorMessage = "已取消",
                    updatedAt = now,
                    canRetry = retrySpecs.containsKey(taskId)
                )
                is TunnelDownloader.SaveResult.Failed -> cur.copy(
                    status = DownloadStatus.FAILED,
                    errorMessage = res.message,
                    updatedAt = now,
                    canRetry = retrySpecs.containsKey(taskId)
                )
            }
            tasks[idx] = finalTask
            saveHistoryLocked()
        }
        if (finalTask != null) {
            postNotification(finalTask, force = true)
            notifyListeners()
        }
        return finalTask
    }

    private fun notifyListeners() {
        val snap = tasksSnapshot()
        mainHandler.post {
            for (listener in listeners) {
                listener(snap)
            }
        }
    }

    private fun ensureNotificationChannel() {
        val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return
        val channel = NotificationChannel(
            CHANNEL_ID,
            context.getString(R.string.download_channel_name),
            NotificationManager.IMPORTANCE_LOW
        ).apply {
            description = context.getString(R.string.download_channel_desc)
            setShowBadge(false)
        }
        nm.createNotificationChannel(channel)
    }

    private fun canPostNotifications(): Boolean {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) !=
                PackageManager.PERMISSION_GRANTED
            ) {
                return false
            }
        }
        return NotificationManagerCompat.from(context).areNotificationsEnabled()
    }

    private fun postNotification(task: DownloadTask, force: Boolean) {
        if (task.notificationId <= 0 || !canPostNotifications()) return
        val now = SystemClock.elapsedRealtime()
        synchronized(lock) {
            val prev = lastNotifyAt[task.id] ?: 0L
            if (!force && now - prev < NOTIFY_MIN_INTERVAL_MS) return
            lastNotifyAt[task.id] = now
        }

        val openIntent = Intent(context, DownloadsActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP
        }
        val openPending = PendingIntent.getActivity(
            context,
            task.notificationId,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val builder = NotificationCompat.Builder(context, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_download)
            .setContentTitle(task.fileName)
            .setContentIntent(openPending)
            .setOnlyAlertOnce(true)
            .setCategory(NotificationCompat.CATEGORY_PROGRESS)

        when (task.status) {
            DownloadStatus.RUNNING -> {
                val pct = task.progressPercent()
                val text = if (pct >= 0) {
                    "$pct% · ${formatBytes(task.bytesDownloaded)} / ${formatBytes(task.totalBytes)}"
                } else if (task.bytesDownloaded > 0L) {
                    "已下载 ${formatBytes(task.bytesDownloaded)}"
                } else {
                    "正在连接下载…"
                }
                val cancelIntent = Intent(context, DownloadCancelReceiver::class.java).apply {
                    putExtra(DownloadCancelReceiver.EXTRA_TASK_ID, task.id)
                }
                val cancelPending = PendingIntent.getBroadcast(
                    context,
                    task.notificationId + 10_000,
                    cancelIntent,
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
                )
                builder
                    .setContentText(text)
                    .setOngoing(true)
                    .setAutoCancel(false)
                    .setProgress(100, pct.coerceAtLeast(0), pct < 0)
                    .addAction(0, "取消", cancelPending)
            }
            DownloadStatus.COMPLETED -> {
                val sizeStr = if (task.totalBytes > 0L) " · ${formatBytes(task.totalBytes)}" else ""
                builder
                    .setContentText("下载完成$sizeStr，点击查看")
                    .setOngoing(false)
                    .setAutoCancel(true)
                    .setProgress(0, 0, false)
            }
            DownloadStatus.FAILED -> {
                builder
                    .setContentText(task.errorMessage ?: "下载失败，点击重试")
                    .setOngoing(false)
                    .setAutoCancel(true)
                    .setProgress(0, 0, false)
            }
            DownloadStatus.CANCELED -> {
                cancelNotification(task.notificationId)
                return
            }
        }

        try {
            NotificationManagerCompat.from(context).notify(task.notificationId, builder.build())
        } catch (_: SecurityException) {
        } catch (_: Exception) {
        }
    }

    private fun cancelNotification(notificationId: Int) {
        if (notificationId <= 0) return
        try {
            NotificationManagerCompat.from(context).cancel(notificationId)
        } catch (_: Exception) {
        }
    }

    private fun trimHistoryLocked() {
        while (tasks.size > MAX_HISTORY) {
            val dropIdx = tasks.indexOfLast { it.status != DownloadStatus.RUNNING }
            if (dropIdx < 0) break
            val dropped = tasks.removeAt(dropIdx)
            retrySpecs.remove(dropped.id)
            lastNotifyAt.remove(dropped.id)
        }
    }

    private fun loadHistory() {
        synchronized(lock) {
            tasks.clear()
            if (!historyFile.isFile) return
            try {
                val root = MiniJson.parseObject(historyFile.readText(Charsets.UTF_8))
                val arr = root["items"] as? List<*> ?: return
                var changed = false
                for (raw in arr) {
                    val m = raw as? Map<*, *> ?: continue
                    val id = (m["id"] as? String)?.takeIf { it.isNotBlank() } ?: continue
                    val fileName = (m["fileName"] as? String)?.takeIf { it.isNotBlank() } ?: "download"
                    val mimeType = (m["mimeType"] as? String)?.takeIf { it.isNotBlank() } ?: "application/octet-stream"
                    val rawStatus = (m["status"] as? String).orEmpty()
                    var status = runCatching { DownloadStatus.valueOf(rawStatus) }.getOrDefault(DownloadStatus.FAILED)
                    var err = m["errorMessage"] as? String
                    if (status == DownloadStatus.RUNNING) {
                        status = DownloadStatus.FAILED
                        err = "上次下载被中断"
                        changed = true
                    }
                    tasks.add(
                        DownloadTask(
                            id = id,
                            fileName = fileName,
                            mimeType = mimeType,
                            status = status,
                            bytesDownloaded = (m["bytesDownloaded"] as? Number)?.toLong() ?: 0L,
                            totalBytes = (m["totalBytes"] as? Number)?.toLong() ?: -1L,
                            contentUri = (m["contentUri"] as? String)?.takeIf { it.isNotBlank() },
                            errorMessage = err?.takeIf { it.isNotBlank() },
                            createdAt = (m["createdAt"] as? Number)?.toLong() ?: System.currentTimeMillis(),
                            updatedAt = (m["updatedAt"] as? Number)?.toLong() ?: System.currentTimeMillis(),
                            notificationId = 0,
                            canRetry = false
                        )
                    )
                    if (tasks.size >= MAX_HISTORY) break
                }
                if (changed) saveHistoryLocked()
            } catch (_: Exception) {
            }
        }
    }

    private fun saveHistoryLocked() {
        try {
            historyFile.parentFile?.mkdirs()
            val payload = mapOf(
                "v" to 1,
                "items" to tasks.take(MAX_HISTORY).map { t ->
                    val map = LinkedHashMap<String, Any?>()
                    map["id"] = t.id
                    map["fileName"] = t.fileName
                    map["mimeType"] = t.mimeType
                    map["status"] = t.status.name
                    map["bytesDownloaded"] = t.bytesDownloaded
                    map["totalBytes"] = t.totalBytes
                    if (!t.contentUri.isNullOrBlank()) map["contentUri"] = t.contentUri
                    if (!t.errorMessage.isNullOrBlank()) map["errorMessage"] = t.errorMessage
                    map["createdAt"] = t.createdAt
                    map["updatedAt"] = t.updatedAt
                    map
                }
            )
            val tmp = File(historyFile.parentFile, "${historyFile.name}.tmp")
            tmp.writeText(MiniJson.stringify(payload), Charsets.UTF_8)
            if (!tmp.renameTo(historyFile)) {
                historyFile.writeText(MiniJson.stringify(payload), Charsets.UTF_8)
                tmp.delete()
            }
        } catch (_: Exception) {
        }
    }

    companion object {
        const val CHANNEL_ID = "ccdesk_downloads"
        private const val MAX_HISTORY = 100
        private const val NOTIFY_MIN_INTERVAL_MS = 350L

        fun formatBytes(bytes: Long): String {
            if (bytes < 0L) return "—"
            if (bytes < 1024L) return "$bytes B"
            val kb = bytes / 1024.0
            if (kb < 1024.0) return String.format(Locale.US, "%.1f KB", kb)
            val mb = kb / 1024.0
            if (mb < 1024.0) return String.format(Locale.US, "%.1f MB", mb)
            val gb = mb / 1024.0
            return String.format(Locale.US, "%.2f GB", gb)
        }
    }
}
