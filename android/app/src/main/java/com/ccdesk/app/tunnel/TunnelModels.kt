package com.ccdesk.app.tunnel

/**
 * Pure-JVM data models for PROTOCOL.md v2 pairing, peer profiles (designed for multi-computer
 * support), routing state, and structured error reporting.
 *
 * Security rule: no toString() method may ever print tokens, pairing codes, cookies, wait secrets,
 * private keys, or room credentials.
 */
data class HostPort(val host: String, val port: Int) {
    init {
        require(host.isNotBlank()) { "Host cannot be blank" }
        require(port in 1..65535) { "Port out of range: $port" }
    }

    fun format(): String = if (host.contains(":") && !host.startsWith("[")) {
        "[$host]:$port"
    } else {
        "$host:$port"
    }

    override fun toString(): String = format()

    companion object {
        fun parse(raw: String): HostPort? {
            val s = raw.trim()
            if (s.isEmpty() || s.any { it.isWhitespace() || it.code < 0x20 }) return null
            val host: String
            val portStr: String
            if (s.startsWith("[")) {
                val close = s.indexOf(']')
                if (close <= 1 || close + 2 > s.length || s[close + 1] != ':') return null
                host = s.substring(1, close)
                portStr = s.substring(close + 2)
            } else {
                val idx = s.lastIndexOf(':')
                if (idx <= 0 || idx == s.length - 1) return null
                host = s.substring(0, idx)
                if (host.contains(':')) return null
                portStr = s.substring(idx + 1)
            }
            val port = portStr.toIntOrNull() ?: return null
            if (port !in 1..65535) return null
            return HostPort(host, port)
        }
    }
}

/**
 * Protocol v2 relay config delivered ONLY after Mac approves pairing (or via GET /api/app/relay).
 * - [address]: relay host:port
 * - [certSha256]: base64url (no padding) SHA-256 of the relay server's self-signed X.509 cert DER (`rk`)
 * - [room]: 16-byte random base64url without padding (`m`)
 * - [token]: 32-byte random device token base64url without padding (`t` = T_dev)
 */
data class RelayConfig(
    val address: HostPort,
    val certSha256: String,
    val room: String,
    val token: String
) {
    fun toJsonMap(): Map<String, Any?> = linkedMapOf(
        "r" to address.format(),
        "rk" to certSha256,
        "m" to room,
        "t" to token
    )

    override fun toString(): String =
        "RelayConfig(address=$address, rk=[present], room=[redacted], tok=[redacted])"

    companion object {
        fun fromJsonMap(map: Map<String, Any?>): RelayConfig? {
            val r = map["r"] as? String ?: return null
            val rk = map["rk"] as? String ?: return null
            val m = map["m"] as? String ?: return null
            val t = map["t"] as? String ?: return null
            val hp = HostPort.parse(r) ?: return null
            if (!ProtocolCrypto.isValidBase64UrlOfByteLen(rk, 32)) return null
            if (!ProtocolCrypto.isValidBase64UrlOfByteLen(m, 16)) return null
            if (!ProtocolCrypto.isValidBase64UrlOfByteLen(t, 32)) return null
            return RelayConfig(hp, rk, m, t)
        }
    }
}

/**
 * Protocol v2 QR code payload (LAN pairing only; contains zero long-term secrets).
 */
data class PairingPayload(
    val pairCode: String,
    val name: String,
    val webFingerprint: String,
    val lanAddresses: List<HostPort>,
    val originHostPort: HostPort
) {
    override fun toString(): String =
        "PairingPayload(name=$name, lanCount=${lanAddresses.size}, pairCode=[redacted])"
}

/**
 * Stored profile for a paired Mac (schema v2, designed for multi-computer support).
 */
data class PeerProfile(
    val id: String,
    val name: String,
    val keyAlias: String,
    val clientCertPem: String,
    val appPort: Int,
    val appFingerprint: String,
    val lanAddresses: List<HostPort>,
    val lastGoodLan: HostPort?,
    val relay: RelayConfig?,
    val addedAt: Long
) {
    override fun toString(): String =
        "PeerProfile(id=$id, name=$name, appPort=$appPort, lanCount=${lanAddresses.size}, hasRelay=${relay != null})"

    fun toJsonMap(): Map<String, Any?> {
        val map = LinkedHashMap<String, Any?>()
        map["id"] = id
        map["name"] = name
        map["keyAlias"] = keyAlias
        map["cert"] = clientCertPem
        map["app"] = appPort
        map["ak"] = appFingerprint
        map["a"] = lanAddresses.map { it.format() }
        if (lastGoodLan != null) map["lastLan"] = lastGoodLan.format()
        if (relay != null) map["relay"] = relay.toJsonMap()
        map["addedAt"] = addedAt
        return map
    }

    companion object {
        fun fromJsonMap(map: Map<String, Any?>): PeerProfile? {
            val id = (map["id"] as? String)?.takeIf { it.isNotBlank() } ?: return null
            val name = (map["name"] as? String)?.takeIf { it.isNotBlank() } ?: "这台电脑"
            val keyAlias = (map["keyAlias"] as? String)?.takeIf { it.isNotBlank() } ?: return null
            val certPem = (map["cert"] as? String)?.takeIf { it.contains("BEGIN CERTIFICATE") } ?: return null
            val appPort = (map["app"] as? Number)?.toInt() ?: return null
            if (appPort !in 1..65535) return null
            val ak = (map["ak"] as? String)?.takeIf { ProtocolCrypto.isValidBase64UrlOfByteLen(it, 32) }
                ?: return null
            val rawAddrs = map["a"] as? List<*> ?: emptyList<Any?>()
            val addrs = rawAddrs.mapNotNull { (it as? String)?.let(HostPort::parse) }
            val lastLan = (map["lastLan"] as? String)?.let(HostPort::parse)
            @Suppress("UNCHECKED_CAST")
            val relayMap = map["relay"] as? Map<String, Any?>
            val relay = if (relayMap != null) {
                RelayConfig.fromJsonMap(relayMap) ?: return null
            } else {
                null
            }
            val addedAt = (map["addedAt"] as? Number)?.toLong() ?: 0L
            return PeerProfile(
                id = id,
                name = name,
                keyAlias = keyAlias,
                clientCertPem = certPem,
                appPort = appPort,
                appFingerprint = ak,
                lanAddresses = addrs,
                lastGoodLan = lastLan,
                relay = relay,
                addedAt = addedAt
            )
        }
    }
}

/**
 * Multi-computer ready storage schema: current UI manages one active peer,
 * while the persisted layout already supports multiple computers.
 */
data class PeerStoreData(
    val schemaVersion: Int = CURRENT_SCHEMA_VERSION,
    val activePeerId: String? = null,
    val peers: List<PeerProfile> = emptyList()
) {
    val activePeer: PeerProfile?
        get() = activePeerId?.let { id -> peers.firstOrNull { it.id == id } } ?: peers.firstOrNull()

    fun toJson(): String {
        val root = LinkedHashMap<String, Any?>()
        root["v"] = schemaVersion
        root["activeId"] = activePeerId
        root["peers"] = peers.map { it.toJsonMap() }
        return MiniJson.stringify(root)
    }

    companion object {
        const val CURRENT_SCHEMA_VERSION = 2

        fun fromJson(json: String): PeerStoreData {
            val root = MiniJson.parseObject(json)
            val version = (root["v"] as? Number)?.toInt() ?: return PeerStoreData()
            // Discard incompatible v1 records cleanly (no mTLS cert/keyAlias in v1)
            if (version != CURRENT_SCHEMA_VERSION) return PeerStoreData()
            val activeId = root["activeId"] as? String
            val rawPeers = root["peers"] as? List<*> ?: emptyList<Any?>()
            val peers = rawPeers.mapNotNull { item ->
                @Suppress("UNCHECKED_CAST")
                (item as? Map<String, Any?>)?.let(PeerProfile::fromJsonMap)
            }
            return PeerStoreData(schemaVersion = version, activePeerId = activeId, peers = peers)
        }
    }
}

enum class TunnelError {
    NO_NETWORK,
    MAC_OFFLINE,
    RELAY_UNREACHABLE,
    RELAY_REFUSED,
    PAIRING_REVOKED,
    WRONG_COMPUTER
}

class TunnelException(
    val error: TunnelError,
    message: String,
    cause: Throwable? = null
) : Exception(message, cause)

enum class RouteKind {
    LAN,
    RELAY
}

data class RouteInfo(
    val kind: RouteKind,
    val target: HostPort,
    val latencyMs: Long,
    val resolvedAtMs: Long
)
