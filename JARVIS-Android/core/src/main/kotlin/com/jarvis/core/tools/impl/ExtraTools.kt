package com.jarvis.core.tools.impl

import com.jarvis.core.engine.Followups
import com.jarvis.core.link.LocationGroups
import com.jarvis.core.model.AssistantReply
import com.jarvis.core.model.Card
import com.jarvis.core.model.CardItem
import com.jarvis.core.model.Outcome
import com.jarvis.core.model.Requirement
import com.jarvis.core.model.ActionType
import com.jarvis.core.model.UiAction
import com.jarvis.core.net.HttpRequest
import com.jarvis.core.search.Places
import com.jarvis.core.settings.Keys
import com.jarvis.core.tools.Args
import com.jarvis.core.tools.Capability
import com.jarvis.core.tools.LockClass
import com.jarvis.core.tools.Tool
import com.jarvis.core.tools.ToolContext
import com.jarvis.core.tools.ToolSpec

/** Shared memory of numbered results (songs, places) and people for "play the 4th one" / "call him" - owned by the engine. */
object FollowupMemory { val f = Followups() }

private fun mapsAction(url: String, label: String = "Open map") = UiAction(label, ActionType.OPEN_URL, mapOf("url" to url))

// ===================================================================================================== find_songs
class FindSongsTool : Tool {
    override val spec = ToolSpec(
        "find_songs", "Look up songs / videos on YouTube and show a numbered list; with pick, play that one (e.g. pick=4 for 'the 4th').",
        mapOf("query" to T.p("Artist, song or kind of music, e.g. 'alan walker best songs'"), "pick" to T.p("Play the Nth result (optional)", "integer")),
        listOf("query"), Capability.MEDIA, LockClass.OPEN, isAction = false, needs = listOf(Requirement.NETWORK),
    )

    override suspend fun execute(args: Args, ctx: ToolContext): Outcome {
        val q = args.str("query", "what", "artist")
        if (q.isEmpty()) return T.fail("Which songs should I look for?", "music")
        val http = ctx.services.extras.http ?: return T.fail("I can't search YouTube from here.", "music")
        val html = try {
            http.execute(HttpRequest("https://www.youtube.com/results?search_query=" + java.net.URLEncoder.encode(q, "UTF-8"), headers = mapOf("User-Agent" to "Mozilla/5.0", "Accept-Language" to "en"), timeoutMs = 10_000)).text
        } catch (e: Exception) { "" }
        val list = Places.parseYoutube(html, 10)
        if (list.isEmpty()) return T.fail("I couldn't reach YouTube to look that up.", "music")
        FollowupMemory.f.rememberList("music", list.map { Followups.Item(it.first, it.first, it.third) })
        val pick = args.int("pick", "number", "n") ?: 0
        if (pick != 0) {
            val it = FollowupMemory.f.pick(pick) ?: return T.fail("There are only ${list.size} results.", "music")
            val r = ctx.services.apps.openUrl(it.url)
            return if (r.ok) Outcome(true, "Opened '${it.title}' (result $pick) on YouTube.", T.reply("Playing ${it.title}.", "play-circle"), verified = r.verified)
            else T.failed(r, "I couldn't open YouTube.", "music")
        }
        val rows = list.mapIndexed { i, t -> "${i + 1}. ${t.first}" to t.second }
        return T.info("Results (numbered; the user can say 'play the 4th'):\n" + rows.joinToString("\n") { it.first + " - " + it.second },
            T.reply("Top results for $q. Say 'play the 2nd one' to play one.", "music", T.items("Songs: $q", "music", rows.take(8))))
    }
}

// ===================================================================================================== places
class PlacesTool : Tool {
    override val spec = ToolSpec(
        "places", "Find places near the user's location (or near a named place) within a radius, ranked by rating, price and distance. " +
            "Use for 'best X near me', 'a cheap Y within 10 km', 'game zone near Koramangala'.",
        mapOf("what" to T.p("What to find, e.g. 'gaming zone with PS5', 'pizza'"), "radius_km" to T.p("Radius in km (default 5)", "number"),
            "sort" to T.p("best | cheap | near"), "price" to T.p("cheap | any"), "near" to T.p("A place name instead of the user's position (optional)")),
        listOf("what"), Capability.INFORMATION, LockClass.PERSONAL, isAction = false, needs = listOf(Requirement.NETWORK),
    )

    override suspend fun execute(args: Args, ctx: ToolContext): Outcome {
        val what = args.str("what", "query", "place")
        if (what.isEmpty()) return T.fail("What kind of place should I look for?", "map-pin")
        val ex = ctx.services.extras
        val http = ex.http ?: return T.fail("Nearby search isn't available here.", "map-pin")
        val radius = (args.raw["radius_km"] as? Number)?.toDouble() ?: args.str("radius_km").split(" ").first().toDoubleOrNull() ?: 5.0
        val near = args.str("near")
        var where = "your location"
        val fix = if (near.isNotEmpty()) {
            where = near
            geocode(http, near)
        } else {
            val (f, why) = ex.location(fresh = true)
            if (f == null) {
                val (pc, _) = ex.pcLocation()
                if (pc == null) return T.fail("$why Or tell me a place: 'near MG Road'.", "map-pin")
                where = "your PC's location"; pc
            } else f
        } ?: return T.fail("I couldn't find '$near' on the map.", "map-pin")
        val places = Places(http)
        val res = places.search(what, fix.lat, fix.lon, radius, args.str("sort", default = "best"), args.str("price"), ctx.services.settings.get(Keys.SERP_API_KEY), where)
        FollowupMemory.f.rememberList("places", res.items.map { Followups.Item(it.title, it.title, it.url) })
        val text = places.summary(res, what)
        val rows = res.items.mapIndexed { i, p -> "${i + 1}. ${p.title}" to listOfNotNull("${p.km} km", p.rating?.let { "$it★" }, p.price.ifEmpty { null }).joinToString(" · ") }
        val reply = AssistantReply(text.lines().first(), icon = "map-pin", card = Card("items", "${what.replaceFirstChar { it.uppercase() }} · ${radius.toInt()} km", icon = "map-pin",
            items = rows.take(8).map { CardItem(it.first, it.second) }), actions = res.items.take(3).map { mapsAction(it.url, it.title.take(24)) })
        return T.info(text, reply)
    }

    private suspend fun geocode(http: com.jarvis.core.net.HttpClient, place: String): com.jarvis.core.ports.GeoFix? = try {
        val r = http.execute(HttpRequest("https://nominatim.openstreetmap.org/search?format=jsonv2&limit=1&q=" + java.net.URLEncoder.encode(place, "UTF-8"),
            headers = mapOf("User-Agent" to Places.UA), timeoutMs = 10_000))
        val first = com.jarvis.core.json.Json.obj(com.jarvis.core.json.Json.list(com.jarvis.core.json.Json.parse(r.text))?.firstOrNull())
        val lat = com.jarvis.core.json.Json.num(first?.get("lat")); val lon = com.jarvis.core.json.Json.num(first?.get("lon"))
        if (lat != null && lon != null) com.jarvis.core.ports.GeoFix(lat, lon, src = "map") else null
    } catch (e: Exception) { null }
}

// ===================================================================================================== location
class LocationTool : Tool {
    override val spec = ToolSpec(
        "location", "Locations: where_am_i (this phone, GPS; turns the user to the location switch when it is off), where_is_pc (the paired PC), " +
            "start_sharing (live location for `minutes` with a group code - like WhatsApp live location), stop_sharing, members (who in the group is where).",
        mapOf("action" to T.p("where_am_i | where_is_pc | start_sharing | stop_sharing | members"), "minutes" to T.p("How long to share", "integer"), "code" to T.p("Group code (optional)")),
        listOf("action"), Capability.INFORMATION, LockClass.PERSONAL,
    )

    override suspend fun execute(args: Args, ctx: ToolContext): Outcome {
        val ex = ctx.services.extras
        return when (args.str("action", default = "where_am_i").lowercase().replace(' ', '_')) {
            "where_am_i", "here", "my_location", "where_is_phone" -> {
                val (f, why) = ex.location(fresh = true)
                if (f == null) T.fail(why, "map-pin") else {
                    val url = LocationGroups.mapsLink(f.lat, f.lon)
                    T.info("Position %.5f, %.5f (±%.0f m).".format(java.util.Locale.ROOT, f.lat, f.lon, f.accM),
                        AssistantReply("You're at %.5f, %.5f (within about %.0f m).".format(java.util.Locale.ROOT, f.lat, f.lon, f.accM), icon = "map-pin", actions = listOf(mapsAction(url)), sensitive = true))
                }
            }
            "where_is_pc", "pc", "computer" -> {
                val (f, why) = ex.pcLocation()
                if (f == null) T.fail(why, "monitor") else T.info("PC at %.5f, %.5f (%s).".format(java.util.Locale.ROOT, f.lat, f.lon, f.src),
                    AssistantReply("Your PC is at %.4f, %.4f%s.".format(java.util.Locale.ROOT, f.lat, f.lon, if (f.src == "ip") " (roughly, from its internet connection)" else ""),
                        icon = "monitor", actions = listOf(mapsAction(LocationGroups.mapsLink(f.lat, f.lon))), sensitive = true))
            }
            "start_sharing", "share" -> {
                val minutes = (args.int("minutes") ?: 60).coerceIn(5, 24 * 60)
                val r = ex.shareLocation(minutes, args.str("code"))
                if (r.ok) Outcome(true, r.message, T.reply(r.message, "navigation"), verified = true) else T.failed(r, "Live location couldn't start.", "navigation")
            }
            "stop_sharing", "stop" -> {
                val r = ex.stopSharing()
                if (r.ok) Outcome(true, r.message.ifEmpty { "Stopped sharing your location." }, T.reply(r.message.ifEmpty { "Stopped sharing your location." }, "map-pin"), verified = true)
                else T.failed(r, "I couldn't stop sharing.", "map-pin")
            }
            "members", "group", "who" -> {
                val (ms, why) = ex.groupMembers(args.str("code"))
                if (ms.isEmpty()) T.fail(why.ifEmpty { "Nobody in the group is sharing right now." }, "navigation")
                else {
                    val rows = ms.map { m -> "${m["name"]}${if (m["me"] == true) " (you)" else ""}" to "%.4f, %.4f".format(java.util.Locale.ROOT, m["lat"] as? Double ?: 0.0, m["lon"] as? Double ?: 0.0) }
                    T.info(rows.joinToString("\n") { "${it.first}: ${it.second}" }, AssistantReply("Live locations in your group.", icon = "navigation", card = Card("items", "Live location", icon = "navigation",
                        items = rows.map { CardItem(it.first, it.second) }), actions = ms.filter { it["me"] != true }.take(3).map { mapsAction(LocationGroups.mapsLink(it["lat"] as Double, it["lon"] as Double), "${it["name"]}".take(20)) }, sensitive = true))
                }
            }
            else -> T.fail("Location: where_am_i, where_is_pc, start_sharing, stop_sharing, members.", "map-pin")
        }
    }
}

// ===================================================================================================== ear
class EarTool : Tool {
    override val spec = ToolSpec(
        "ear", "Walls with Ear: listen = hear the paired PC's microphone live on this phone; stream = let the PC hear this phone's microphone; stop. The other device must allow it.",
        mapOf("action" to T.p("listen | stream | stop")), listOf("action"), Capability.COMMUNICATION, LockClass.CONSEQUENTIAL,
    )

    override suspend fun execute(args: Args, ctx: ToolContext): Outcome {
        val r = ctx.services.extras.ear(args.str("action", default = "listen").lowercase())
        return if (r.ok) Outcome(true, r.message, T.reply(r.message, "radio"), verified = true) else T.failed(r, "Walls with Ear didn't start.", "radio")
    }
}

// ===================================================================================================== split screen / floating window
class SplitScreenTool : Tool {
    override val spec = ToolSpec(
        "open_split", "Open an app in split screen next to what is on screen, or in a floating (pop-up) window when the phone supports it.",
        mapOf("app" to T.p("App name"), "mode" to T.p("split | floating")), listOf("app"), Capability.APP_LAUNCH, LockClass.ADMIN,
    )

    override suspend fun execute(args: Args, ctx: ToolContext): Outcome {
        val app = args.str("app", "target", "name")
        if (app.isEmpty()) return T.fail("Which app?", "columns")
        val r = ctx.services.extras.openSplit(app, args.str("mode").lowercase().startsWith("float"))
        return if (r.ok) Outcome(true, r.message, T.reply(r.message, "columns"), verified = r.verified) else T.failed(r, "I couldn't open it in split screen.", "columns")
    }
}
