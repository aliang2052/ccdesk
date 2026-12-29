package com.ccdesk.app.storage

import android.content.Context
import com.ccdesk.app.tunnel.HostPort
import com.ccdesk.app.tunnel.LocalTunnelServer
import com.ccdesk.app.tunnel.PeerProfile
import com.ccdesk.app.tunnel.PeerStoreData
import com.ccdesk.app.tunnel.RelayConfig

/**
 * Stores paired Mac profiles encrypted with Android Keystore AES-256-GCM.
 * Data schema already supports multiple computers while current UI manages a single active peer.
 */
class PeerRepository(
    context: Context,
    private val verifyKeyStore: VerifyKeyStore = VerifyKeyStore(context),
    private val onPeerRemoved: (String) -> Unit = {},
    private val onAllPeersCleared: () -> Unit = {}
) {
    private val prefs = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
    private val cipher = KeystoreCipher()
    private val lock = Any()

    @Volatile
    private var cachedStore: PeerStoreData? = null

    fun loadStore(): PeerStoreData {
        synchronized(lock) {
            cachedStore?.let { return it }
            // Clean up any legacy v1 data without mTLS credentials
            if (prefs.contains(KEY_LEGACY_PEERS_V1_ENC)) {
                prefs.edit().remove(KEY_LEGACY_PEERS_V1_ENC).apply()
            }
            val encrypted = prefs.getString(KEY_PEERS_V2_ENC, null)
            val parsed = if (encrypted != null) {
                val json = cipher.decrypt(encrypted)
                if (json != null) {
                    try {
                        PeerStoreData.fromJson(json)
                    } catch (_: Exception) {
                        PeerStoreData()
                    }
                } else {
                    PeerStoreData()
                }
            } else {
                PeerStoreData()
            }
            cachedStore = parsed
            return parsed
        }
    }

    fun getActivePeer(): PeerProfile? = loadStore().activePeer

    /**
     * Replaces the single active computer while preserving the multi-computer storage structure.
     * Deletes any replaced peer's Android Keystore EC private key so stale keys do not linger.
     */
    fun saveSinglePeer(profile: PeerProfile) {
        synchronized(lock) {
            val previous = loadStore().peers
            for (old in previous) {
                if (old.keyAlias != profile.keyAlias) {
                    DeviceIdentityStore.deleteKey(old.keyAlias)
                }
                if (old.id != profile.id || old.keyAlias != profile.keyAlias) {
                    verifyKeyStore.deleteKeyForPeer(old)
                }
                if (old.id != profile.id) {
                    onPeerRemoved(old.id)
                }
            }
            val next = PeerStoreData(
                schemaVersion = PeerStoreData.CURRENT_SCHEMA_VERSION,
                activePeerId = profile.id,
                peers = listOf(profile)
            )
            persistLocked(next)
        }
    }

    fun updateLastGoodLan(peerId: String, addr: HostPort) {
        synchronized(lock) {
            val cur = loadStore()
            var changed = false
            val updatedPeers = cur.peers.map { p ->
                if (p.id == peerId && p.lastGoodLan != addr) {
                    changed = true
                    p.copy(lastGoodLan = addr)
                } else {
                    p
                }
            }
            if (changed) {
                persistLocked(cur.copy(peers = updatedPeers))
            }
        }
    }

    fun updateRelayConfig(peerId: String, relay: RelayConfig?) {
        synchronized(lock) {
            val cur = loadStore()
            var changed = false
            val updatedPeers = cur.peers.map { p ->
                if (p.id == peerId && p.relay != relay) {
                    changed = true
                    p.copy(relay = relay)
                } else {
                    p
                }
            }
            if (changed) {
                persistLocked(cur.copy(peers = updatedPeers))
            }
        }
    }

    fun clearAllPeers() {
        synchronized(lock) {
            val existing = loadStore().peers
            for (peer in existing) {
                DeviceIdentityStore.deleteKey(peer.keyAlias)
                verifyKeyStore.deleteKeyForPeer(peer)
            }
            verifyKeyStore.clearAllSyncedState()
            onAllPeersCleared()
            cachedStore = PeerStoreData()
            prefs.edit()
                .remove(KEY_PEERS_V2_ENC)
                .remove(KEY_LEGACY_PEERS_V1_ENC)
                .apply()
        }
    }

    fun getRememberedTunnelPort(): Int {
        val port = prefs.getInt(KEY_TUNNEL_PORT, LocalTunnelServer.DEFAULT_PORT)
        return if (port in 1024..65535) port else LocalTunnelServer.DEFAULT_PORT
    }

    fun setRememberedTunnelPort(port: Int) {
        if (port in 1024..65535) {
            prefs.edit().putInt(KEY_TUNNEL_PORT, port).apply()
        }
    }

    private fun persistLocked(data: PeerStoreData) {
        val encrypted = cipher.encrypt(data.toJson())
        prefs.edit().putString(KEY_PEERS_V2_ENC, encrypted).apply()
        cachedStore = data
    }

    companion object {
        private const val PREFS_NAME = "ccdesk_secure_store"
        private const val KEY_LEGACY_PEERS_V1_ENC = "peers_v1_enc"
        private const val KEY_PEERS_V2_ENC = "peers_v2_enc"
        private const val KEY_TUNNEL_PORT = "tunnel_port"
    }
}
