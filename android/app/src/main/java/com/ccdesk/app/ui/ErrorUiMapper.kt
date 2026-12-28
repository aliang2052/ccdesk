package com.ccdesk.app.ui

import com.ccdesk.app.tunnel.TunnelError

data class ErrorDisplay(
    val title: String,
    val detail: String,
    val showRetry: Boolean = true
)

object ErrorUiMapper {
    fun describe(error: TunnelError): ErrorDisplay {
        return when (error) {
            TunnelError.NO_NETWORK -> ErrorDisplay(
                title = "手机没网",
                detail = "当前没有可用的 Wi‑Fi 或移动网络，请检查手机网络设置后重试。"
            )
            TunnelError.MAC_OFFLINE -> ErrorDisplay(
                title = "电脑没开或睡着了",
                detail = "没有连上你的电脑。请确认电脑已开机、未休眠，且 CCDesk 的手机访问已开启。"
            )
            TunnelError.RELAY_UNREACHABLE -> ErrorDisplay(
                title = "转发服务器连不上",
                detail = "当前不在同一局域网，且暂时无法连上转发服务器，请稍后再试。"
            )
            TunnelError.RELAY_REFUSED -> ErrorDisplay(
                title = "暂时连不上电脑",
                detail = "电脑可能刚开机，还没连上转发服务器，请过一分钟再试。如果一直这样，说明这台手机的配对已取消，需要重新扫码。"
            )
            TunnelError.PAIRING_REVOKED -> ErrorDisplay(
                title = "配对已取消",
                detail = "这台手机已不在电脑的已配对列表中，请重新扫码连接电脑。"
            )
            TunnelError.WRONG_COMPUTER -> ErrorDisplay(
                title = "这不是你配对的那台电脑",
                detail = "当前连接到的设备安全指纹与配对时不一致，已自动拦截以保护你的数据。"
            )
        }
    }
}
