package com.onvifscan.app.onvif

/**
 * Tiny, prefix-agnostic XML reader. Cameras use many different namespace
 * prefixes, so we match by local tag name only, like the Python version does.
 * Avoids pulling in a full XML library for the handful of fields we read.
 */
object Soap {

    /** Text content of the first element whose local name is [tag]. */
    fun text(xml: String, tag: String, default: String = ""): String {
        val m = tagRegex(tag).find(xml) ?: return default
        return unescape(m.groupValues[1].trim())
    }

    /** Raw inner XML of every element whose local name is [tag]. */
    fun allBlocks(xml: String, tag: String): List<String> {
        val out = ArrayList<String>()
        val re = Regex("<(?:[\\w.-]+:)?$tag\\b[^>]*>(.*?)</(?:[\\w.-]+:)?$tag>",
            setOf(RegexOption.DOT_MATCHES_ALL, RegexOption.IGNORE_CASE))
        for (m in re.findAll(xml)) out.add(m.groupValues[1])
        return out
    }

    /** Whole element (opening tag + inner + closing) of every [tag] — keeps attributes. */
    fun allElements(xml: String, tag: String): List<String> {
        val out = ArrayList<String>()
        val re = Regex("<(?:[\\w.-]+:)?$tag\\b[^>]*>.*?</(?:[\\w.-]+:)?$tag>",
            setOf(RegexOption.DOT_MATCHES_ALL, RegexOption.IGNORE_CASE))
        for (m in re.findAll(xml)) out.add(m.value)
        return out
    }

    /** Attribute value (e.g. token="...") on the first opening tag [tag]. */
    fun attr(xml: String, tag: String, attr: String): String {
        val re = Regex("<(?:[\\w.-]+:)?$tag\\b[^>]*\\b$attr=\"([^\"]*)\"",
            RegexOption.IGNORE_CASE)
        return re.find(xml)?.groupValues?.get(1) ?: ""
    }

    private fun tagRegex(tag: String) =
        Regex("<(?:[\\w.-]+:)?$tag\\b[^>]*>(.*?)</(?:[\\w.-]+:)?$tag>",
            setOf(RegexOption.DOT_MATCHES_ALL, RegexOption.IGNORE_CASE))

    fun escape(s: String): String = s
        .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        .replace("\"", "&quot;").replace("'", "&apos;")

    private fun unescape(s: String): String = s
        .replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", "\"")
        .replace("&apos;", "'").replace("&amp;", "&")
}
