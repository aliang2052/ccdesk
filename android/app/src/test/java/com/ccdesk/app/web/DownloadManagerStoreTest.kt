package com.ccdesk.app.web

import org.junit.Assert.assertEquals
import org.junit.Test

class DownloadManagerStoreTest {

    @Test
    fun formatBytes_formatsUnitsCleanly() {
        assertEquals("—", DownloadManagerStore.formatBytes(-1L))
        assertEquals("0 B", DownloadManagerStore.formatBytes(0L))
        assertEquals("512 B", DownloadManagerStore.formatBytes(512L))
        assertEquals("1.0 KB", DownloadManagerStore.formatBytes(1024L))
        assertEquals("1.5 MB", DownloadManagerStore.formatBytes((1.5 * 1024 * 1024).toLong()))
        assertEquals("2.00 GB", DownloadManagerStore.formatBytes(2L * 1024 * 1024 * 1024))
    }

    @Test
    fun downloadTask_progressPercent_handlesKnownUnknownAndDone() {
        val unknown = DownloadTask(
            id = "1",
            fileName = "a.bin",
            mimeType = "application/octet-stream",
            status = DownloadStatus.RUNNING,
            bytesDownloaded = 2048L,
            totalBytes = -1L
        )
        assertEquals(-1, unknown.progressPercent())

        val halfway = unknown.copy(bytesDownloaded = 500L, totalBytes = 1000L)
        assertEquals(50, halfway.progressPercent())

        val done = unknown.copy(status = DownloadStatus.COMPLETED, bytesDownloaded = 2048L, totalBytes = -1L)
        assertEquals(100, done.progressPercent())
    }
}
