package dev.lengeas.sdk

/** Supabase token provider interface. The SDK never stores credentials. */
interface TokenProvider {
    /** Returns the current bearer credential; refreshes on demand. */
    fun token(): String
}

class StaticTokenProvider(private val value: String) : TokenProvider {
    init {
        require(value.isNotEmpty()) { "token_value_required" }
    }

    override fun token(): String = value
}
