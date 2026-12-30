package com.ccdesk.app.web

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.ccdesk.app.CCDeskApp

/** Internal non-exported receiver for cancelling an active download from its notification action. */
class DownloadCancelReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        val taskId = intent?.getStringExtra(EXTRA_TASK_ID) ?: return
        (context.applicationContext as? CCDeskApp)?.downloadManager?.cancel(taskId)
    }

    companion object {
        const val EXTRA_TASK_ID = "task_id"
    }
}
