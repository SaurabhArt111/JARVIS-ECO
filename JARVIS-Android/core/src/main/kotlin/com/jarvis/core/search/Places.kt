package com.jarvis.core.search

import com.jarvis.core.json.Json
import com.jarvis.core.link.LocationGroups
import com.jarvis.core.net.HttpClient
import com.jarvis.core.net.HttpRequest
import java.net.URLEncoder
import kotlin.math.log10

/**
 * Places near a position, ranked by rating, price and distance (the same rules as JARVIS-Desktop/Backend/ai/Places.py).
 * Google Maps through SerpAPI when a key is set (ratings, reviews, price level); otherwise OpenStreetMap (free; no ratings or prices - said so).
 */
class Places(private val http: HttpClient) {
    data class Place(
        val title: String, val rating: Double? = null, val reviews: Int = 0, val price: String = "", val priceLevel: Int = 0, val address: String = "",
        val type: String = "", val open: String = "", val phone: String = "", val lat: Double, val lon: Double, var km: Double = 0.0, var url: String = "",
    )
    data class Result(val ok: Boolean, val items: List<Place> = emptyList(), val source: String = "", val radiusKm: Double = 5.0, val where: String = "", val cheap: Boolean = false, val text: String = "")

    suspend fun search(what: String, lat: Double, lon: Double, radiusKm0: Double, sort: String = "best", price: String = "", serpKey: String = "", where: String = "you", limit: Int = 6): Result {
        val radiusKm = radiusKm0.coerceIn(0.3, 50.0)
        var source = "OpenStreetMap"
        var items: List<Place> = emptyList()
        if (serpKey.isNotBlank()) {
            items = try { serp(what, lat, lon, radiusKm, serpKey) } catch (e: Exception) { emptyList() }
            if (items.isNotEmpty()) source = "Google Maps"
        }
        if (items.isEmpty()) { items = try { overpass(what, lat, lon, radiusKm) } catch (e: Exception) { emptyList() }; source = "OpenStreetMap" }
        items.forEach { it.km = Math.round(LocationGroups.distanceKm(lat, lon, it.lat, it.lon) * 10) / 10.0; it.url = LocationGroups.mapsLink(it.lat, it.lon, it.title) }
        val cheap = CHEAP.containsMatchIn("$what $price") || price.lowercase() in setOf("cheap", "low", "budget")
        val ranked = items.filter { it.km <= radiusKm * 1.05 }.sortedByDescending { score(it, sort.lowercase(), cheap, radiusKm) }.take(limit)
        return Result(true, ranked, source, radiusKm, where, cheap)
    }

    fun summary(r: Result, what: String): String {
        if (!r.ok) return r.text
        if (r.items.isEmpty()) return "I found no $what within ${fmt(r.radiusKm)} km of ${r.where} on ${r.source}. Try a bigger radius."
        val lines = r.items.mapIndexed { i, p ->
            val bits = mutableListOf("${p.km} km")
            p.rating?.let { bits += "$it★ (${p.reviews})" }
            if (p.price.isNotEmpty()) bits += p.price
            if (p.open.isNotEmpty()) bits += p.open.take(40)
            "${i + 1}. ${p.title} - ${bits.joinToString(", ")}" + if (p.address.isNotEmpty()) " - ${p.address}" else ""
        }
        val note = if (r.source == "Google Maps") "" else " OpenStreetMap has no ratings or prices; add a SerpAPI key in Settings for Google Maps ratings."
        return "${what.replaceFirstChar { it.uppercase() }} within ${fmt(r.radiusKm)} km of ${r.where} (${r.source}):\n" + lines.joinToString("\n") + "\nSay 'open the 2nd one' for directions.$note"
    }

    private fun fmt(d: Double) = if (d == Math.floor(d)) d.toInt().toString() else d.toString()

    private suspend fun serp(q: String, lat: Double, lon: Double, radiusKm: Double, key: String): List<Place> {
        val zoom = when { radiusKm <= 2 -> 15; radiusKm <= 8 -> 13; radiusKm <= 20 -> 12; else -> 11 }
        val url = "https://serpapi.com/search.json?engine=google_maps&type=search&q=${enc(q)}&ll=${enc("@$lat,$lon,${zoom}z")}&api_key=${enc(key)}"
        val r = http.execute(HttpRequest(url, timeoutMs = 20_000))
        if (!r.ok) return emptyList()
        val j = Json.parseObjectOrNull(r.text) ?: return emptyList()
        return Json.list(j["local_results"]).orEmpty().mapNotNull { o ->
            val m = Json.obj(o) ?: return@mapNotNull null
            val g = Json.obj(m["gps_coordinates"]) ?: return@mapNotNull null
            val la = Json.num(g["latitude"]) ?: return@mapNotNull null
            val lo = Json.num(g["longitude"]) ?: return@mapNotNull null
            val price = Json.str(m["price"]).orEmpty()
            Place(Json.str(m["title"]).orEmpty(), Json.num(m["rating"])?.takeIf { it > 0 }, Json.int(m["reviews"]) ?: 0, price, priceLevel(price),
                Json.str(m["address"]).orEmpty(), Json.str(m["type"]).orEmpty(), Json.str(Json.obj(m["operating_hours"])?.get("today")) ?: Json.str(m["hours"]).orEmpty(),
                Json.str(m["phone"]).orEmpty(), la, lo)
        }
    }

    private suspend fun overpass(q: String, lat: Double, lon: Double, radiusKm: Double): List<Place> {
        val tags = CATEGORIES.filter { it.first.containsMatchIn(q) }.flatMap { it.second }.distinct()
        val r = (radiusKm * 1000).toInt()
        val parts = tags.map { "nwr[\"$it\"](around:$r,$lat,$lon);" }.toMutableList()
        val word = Regex("[^\\w ]").replace(Regex("\\b(best|good|nice|near|nearby|me|my|the|a|an|place|places|shop|shops|store|area|with|for|in|of)\\b", RegexOption.IGNORE_CASE).replace(q, " "), "").trim()
        val first = word.split(" ").first().filter { it.isLetterOrDigit() }
        if (first.isNotEmpty() && tags.isEmpty()) parts += "nwr[\"name\"~\"$first\",i](around:$r,$lat,$lon);"
        if (parts.isEmpty()) return emptyList()
        val query = "[out:json][timeout:20];(${parts.joinToString("")});out center 60;"
        for (url in listOf("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter")) {
            val res = try { http.execute(HttpRequest(url, "POST", mapOf("Content-Type" to "application/x-www-form-urlencoded", "User-Agent" to UA), "data=" + enc(query), 25_000)) } catch (e: Exception) { null }
            if (res == null || !res.ok) continue
            val j = Json.parseObjectOrNull(res.text) ?: continue
            return Json.list(j["elements"]).orEmpty().mapNotNull { o ->
                val e = Json.obj(o) ?: return@mapNotNull null
                val t = Json.obj(e["tags"]) ?: return@mapNotNull null
                val name = Json.str(t["name"]) ?: return@mapNotNull null
                val la = Json.num(e["lat"]) ?: Json.num(Json.obj(e["center"])?.get("lat")) ?: return@mapNotNull null
                val lo = Json.num(e["lon"]) ?: Json.num(Json.obj(e["center"])?.get("lon")) ?: return@mapNotNull null
                val addr = listOfNotNull(Json.str(t["addr:housenumber"]), Json.str(t["addr:street"]), Json.str(t["addr:suburb"]) ?: Json.str(t["addr:city"])).joinToString(", ")
                Place(name, address = addr, type = listOf("amenity", "leisure", "shop", "tourism").firstNotNullOfOrNull { Json.str(t[it]) }.orEmpty(),
                    open = Json.str(t["opening_hours"]).orEmpty(), phone = Json.str(t["phone"]) ?: Json.str(t["contact:phone"]).orEmpty(), lat = la, lon = lo)
            }
        }
        return emptyList()
    }

    companion object {
        const val UA = "JARVIS-Android (personal assistant; nearby search)"
        private fun enc(s: String) = URLEncoder.encode(s, "UTF-8")
        private val CHEAP = Regex("\\b(cheap|cheapest|affordable|budget|low price|good price|reasonable|inexpensive|value)\\b", RegexOption.IGNORE_CASE)

        fun priceLevel(p: String?): Int {
            if (p.isNullOrBlank()) return 0
            val n = p.count { it in "₹$€£" }
            if (n > 0) return minOf(4, n)
            Regex("(\\d+)").find(p.replace(",", ""))?.let { val v = it.groupValues[1].toInt(); return if (v < 300) 1 else if (v < 800) 2 else if (v < 2000) 3 else 4 }
            return mapOf("inexpensive" to 1, "moderate" to 2, "expensive" to 3, "very expensive" to 4)[p.lowercase()] ?: 0
        }

        fun score(p: Place, sort: String, cheap: Boolean, radius: Double): Double {
            if (sort == "near") return -p.km
            val r = p.rating ?: 0.0
            var s = if (r > 0) r * log10(p.reviews + 10.0) else 0.5
            if (cheap && p.priceLevel > 0) s -= (p.priceLevel - 1) * 0.6
            if (sort == "cheap" && p.priceLevel > 0) s -= p.priceLevel * 1.5
            s -= 0.15 * (p.km / maxOf(1.0, radius)) * 5
            return s
        }

        private fun c(pat: String, vararg tags: String) = Regex(pat, RegexOption.IGNORE_CASE) to tags.toList()
        val CATEGORIES = listOf(
            c("game ?zone|gaming|arcade|playstation|\\bps ?[345]?\\b|xbox|video ?games?|esports|lan ?(?:cafe|center)", "leisure\"=\"amusement_arcade", "shop\"=\"video_games", "amenity\"=\"internet_cafe", "leisure\"=\"adult_gaming_centre"),
            c("cafe|coffee", "amenity\"=\"cafe"),
            c("restaurant|food|dinner|lunch|biryani|pizza|burger|dhaba|eat", "amenity\"=\"restaurant", "amenity\"=\"fast_food"),
            c("park|garden", "leisure\"=\"park", "leisure\"=\"garden"),
            c("gym|fitness", "leisure\"=\"fitness_centre"),
            c("hospital|clinic|doctor", "amenity\"=\"hospital", "amenity\"=\"clinic", "amenity\"=\"doctors"),
            c("pharmacy|chemist|medical store|medicine", "amenity\"=\"pharmacy"),
            c("\\batm\\b", "amenity\"=\"atm"), c("bank", "amenity\"=\"bank"),
            c("petrol|fuel|gas station|diesel", "amenity\"=\"fuel"), c("ev charg|charging station", "amenity\"=\"charging_station"),
            c("hotel|stay|lodge", "tourism\"=\"hotel", "tourism\"=\"guest_house"), c("mall", "shop\"=\"mall"),
            c("supermarket|grocery|kirana", "shop\"=\"supermarket", "shop\"=\"convenience"), c("salon|barber|hair", "shop\"=\"hairdresser", "shop\"=\"beauty"),
            c("cinema|movie|theatre|theater", "amenity\"=\"cinema"), c("bar|pub|brewery", "amenity\"=\"bar", "amenity\"=\"pub"), c("bakery|cake", "shop\"=\"bakery"),
            c("school|college", "amenity\"=\"school", "amenity\"=\"college"), c("temple|church|mosque|gurudwara", "amenity\"=\"place_of_worship"),
            c("bowling", "leisure\"=\"bowling_alley"), c("turf|football|cricket ground|sports", "leisure\"=\"pitch", "leisure\"=\"sports_centre"),
        )

        /** YouTube search results (title, channel, url) from the results page, no API key. Same parser as the desktop. */
        fun parseYoutube(html: String, n: Int = 10): List<Triple<String, String, String>> {
            val out = ArrayList<Triple<String, String, String>>()
            val seen = HashSet<String>()
            for (m in Regex("\"videoRenderer\":\\{\"videoId\":\"([\\w-]{11})\"").findAll(html)) {
                val vid = m.groupValues[1]
                if (!seen.add(vid)) continue
                val chunk = html.substring(m.range.last + 1, minOf(html.length, m.range.last + 6001))
                val t = Regex("\"title\":\\{\"runs\":\\[\\{\"text\":\"((?:[^\"\\\\]|\\\\.)*)\"").find(chunk) ?: continue
                val c = Regex("\"(?:ownerText|longBylineText)\":\\{\"runs\":\\[\\{\"text\":\"((?:[^\"\\\\]|\\\\.)*)\"").find(chunk)
                val title = Json.str(Json.parse("\"" + t.groupValues[1] + "\"")) ?: continue
                val ch = c?.let { Json.str(Json.parse("\"" + it.groupValues[1] + "\"")) }.orEmpty()
                out += Triple(title, ch, "https://www.youtube.com/watch?v=$vid")
                if (out.size >= n) break
            }
            return out
        }
    }
}
