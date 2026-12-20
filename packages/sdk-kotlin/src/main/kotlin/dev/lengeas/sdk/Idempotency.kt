package dev.lengeas.sdk

import java.security.SecureRandom

/** Idempotency key helpers for value-changing commands. */
object Idempotency {
    private val random = SecureRandom()

    fun newKey(): String {
        val bytes = ByteArray(16)
        random.nextBytes(bytes)
        return "idem-" + bytes.joinToString("") { "%02x".format(it) }
    }

    fun commandFingerprint(actionId: String, payloadJson: String): String {
        val digest = java.security.MessageDigest.getInstance("SHA-256")
        val bytes = digest.digest("{\"action_id\":\"$actionId\",\"payload\":$payloadJson}".toByteArray())
        return bytes.take(8).joinToString("") { "%02x".format(it) }
    }
}
