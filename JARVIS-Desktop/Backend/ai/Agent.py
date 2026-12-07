# -*- coding: utf-8 -*-
"""The single brain.

Everything the user says - typed or spoken - arrives here first. The chat AI reads it (fixing speech-recognition slips),
decides what is needed and calls tools: open an app, snap two windows side by side, set a reminder, answer a question ...
Several tools can be called in one go, and the AI answers the conversational parts itself, in the same reply and with the
same memory. Tools only act and report; they never decide.

    run(text, ctx, on_step=callback)  ->  Result      (raises LLM.LLMError when no AI can be reached)

Loop: ask the AI -> run the tools it asked for -> give it the results -> repeat until it answers with plain text.
"""
import json
import re
import threading

from Backend.ai import Chatbot, LLM, Tools
from Backend.core import Config, Context
from Backend.core.Config import log
from Backend.core.Result import Result

CARD_PRIORITY = ["browse", "generating", "images", "music", "calendar", "system", "weather", "items", "shot", "timer", "level", "window", "windows", "displays",
                 "device", "stats", "info"]
_SCORE = {t: len(CARD_PRIORITY) - i for i, t in enumerate(CARD_PRIORITY)}


def _label(name: str, a: dict) -> str:
    g = lambda *k: next((str(a[x]) for x in k if a.get(x)), "")                      # noqa: E731
    act = g("action")
    return {
        "open": f"Opening {g('target', 'app')}…", "close": f"Closing {g('app')}…", "play": f"Finding {g('query')}…",
        "media": {"now_playing": "Checking what's playing…"}.get(act, "Controlling the music…"),
        "window": {"list": "Looking at your windows…", "side_by_side": f"Putting {g('app')} and {g('app2')} side by side…", "snap": f"Snapping {g('app')}…",
                   "list_displays": "Checking your displays…"}.get(act, "Arranging windows…"),
        "system": {"stats": "Reading your system…", "screenshot": "Taking a screenshot…"}.get(act, "Adjusting your PC…"),
        "reminder": {"add": "Setting a reminder…", "list": "Checking your reminders…"}.get(act, "Updating a reminder…"),
        "note": {"add": "Saving a note…", "list": "Reading your notes…"}.get(act, "Updating a note…"),
        "timer": "Starting a timer…" if act == "start" else "Checking the timer…", "web_search": "Searching the web…", "search_in_browser": "Searching…",
        "weather": "Checking the weather…", "message": f"Messaging {g('to')}…", "call": "Starting the call…", "save_document": "Saving your document…",
        "image": "Creating your image…", "keyboard": "Typing…", "calculate": "Calculating…", "jarvis": "On it…",
        "find_songs": f"Finding {g('query')}…", "places": f"Looking for {g('what')} nearby…", "location": "Checking the location…",
        "ear": "Connecting to your phone's microphone…", "make_skill": "Writing a new skill…", "skill": "Running your skill…", "phone": "Handing over to your phone…",
    }.get(name, "Working…")


def _pick_card(outs):
    best, score = None, -1
    for o in outs:
        c = (o.result.card if o.result else None)
        if not c:
            continue
        s = _SCORE.get(c.get("type"), 0)
        if s >= score:                             # later cards win ties
            best, score = c, s
    return best


def garbled(text: str) -> bool:
    """Degenerate model output (a wall of dots, one word repeated, mostly punctuation) - never show or speak it."""
    t = (text or "").strip()
    if len(t) < 30:
        return False
    alnum = sum(c.isalnum() for c in t)
    if alnum / len(t) < 0.45:
        return True
    if re.search(r"(?:\.{2,}\s*){6,}|(.)\1{14,}", t):
        return True
    words = re.findall(r"\w+", t.lower())
    return len(words) >= 12 and len(set(words)) / len(words) < 0.2


def _fallback_text(outs) -> str:
    return " ".join(o.result.text if (o.result and o.result.text) else o.text for o in outs[-3:] if o.text) or "Done."


def run(text: str, ctx, on_step=None, world: str = "") -> Result:
    max_steps = max(2, min(10, int(Config.get("AgentMaxSteps", "6") or 6)))
    messages = [{"role": "system", "content": Chatbot.agent_prompt(world or Context.block(ctx.scheduler, ctx.dialog))}]
    messages += Chatbot.recent(Chatbot.CONTEXT_TURNS)
    messages.append({"role": "user", "content": text})
    outs, seen, final, nudged = [], set(), "", False
    called_any, forced = False, False
    must_act = Tools.needs_tool(text)

    for step in range(max_steps):
        msg = LLM.chat_tools(messages, Tools.SCHEMAS, temperature=0.3, max_tokens=900, timeout=35, role="agent", force=forced and not called_any)
        calls = [c for c in msg.tool_calls if (c.name, json.dumps(c.args, sort_keys=True)) not in seen]

        if not calls:
            # The request obviously needs a tool ("set the volume to 40", "what are my reminders?") but the AI only talked: make it act.
            if must_act and not called_any and not forced:
                forced = True
                log.info("agent: %r needs a tool but the AI only replied in words - requiring a tool call", text[:60])
                messages.append({"role": "assistant", "content": msg.content or "(no tool called)"})
                messages.append({"role": "user", "content": "(system note) That request needs a tool - nothing has happened yet. Call the right tool now."})
                continue
            final = Chatbot.clean(msg.content)
            if garbled(final):
                final = _fallback_text(outs) if outs else "Sorry, I didn't get a clear answer from the AI there - please try again."
            if not final and outs:
                final = _fallback_text(outs)
            # honesty guard: it SAYS it did something, but no tool ran in this whole turn
            if final and not called_any and not nudged and Context.claims_action(final):
                nudged = True
                messages.append({"role": "assistant", "content": final})
                messages.append({"role": "user", "content": "(system note) You described doing something, but you did not call any tool, so nothing happened. "
                                 "Call the right tool now, or tell the user plainly that you have not done it."})
                final = ""
                continue
            break

        messages.append(msg.canonical())
        step_outs = []
        for c in calls:
            seen.add((c.name, json.dumps(c.args, sort_keys=True)))
            if on_step:
                try:
                    on_step(_label(c.name, c.args), c.name)
                except Exception:
                    pass
            o = Tools.execute(c.name, c.args, ctx)
            log.info("tool %s %s -> ok=%s | %s", c.name, json.dumps(c.args, ensure_ascii=False)[:160], o.ok, o.text[:160].replace("\n", " "))
            outs.append(o)
            step_outs.append((c, o))
            messages.append({"role": "tool", "tool_call_id": c.id, "name": c.name, "content": o.to_model()})
        called_any = True

        # Pictures: the reply is fixed text (a second AI call here once produced a wall of dots) - the picture itself is the answer.
        img = next((o for c, o in step_outs if c.name == "image" and o.ok and o.result), None)
        if img is not None:
            final = img.result.text
            break
        # Fast path: the AI already worded the answer next to its tool calls and nothing needs reading back to it.
        if msg.content.strip() and not garbled(msg.content) and all(c.name in Tools.ACTION_TOOLS and o.ok and not o.info for c, o in step_outs):
            final = Chatbot.clean(msg.content)
            break
    else:
        final = final or _fallback_text(outs)

    if not final or garbled(final):
        final = _fallback_text(outs) if outs else "I didn't catch that - could you say it again?"
    return _compose(final, outs, called_any)


def _compose(final: str, outs, called_any: bool) -> Result:
    card = _pick_card(outs)
    extra = {}
    sources = []
    for o in outs:
        if o.result:
            for k in ("goto", "widget", "job"):
                if k in o.result.extra:
                    extra[k] = o.result.extra[k]
            sources += o.result.extra.get("sources", [])
    if sources:
        extra["sources"] = sources[:4]
        extra["display_text"] = final.rstrip() + "\n\nSources: " + "  ·  ".join(f"[{t[:60]}]({u})" for t, u in sources[:4] if u)

    # Several websites in one request: the first keeps the countdown card, the others open straight away.
    browse_cards = [o.result.card for o in outs if o.result and (o.result.card or {}).get("type") == "browse"]
    if len(browse_cards) > 1:
        card = browse_cards[0]
        extra["open_now"] = [c["url"] for c in browse_cards[1:] if c.get("url")]

    cards = [o.result.card for o in outs if o.result and o.result.card and o.result.card.get("type") not in ("info",) and o.result.card is not card]
    if cards:
        extra["cards"] = cards[:3]

    ok_all = (not outs) or any(o.ok for o in outs)
    blocked = any(o.result and o.result.kind == "blocked" for o in outs)
    icon = (card or {}).get("icon") if card and card.get("type") == "info" else None
    if not icon:
        icon = next((o.result.icon for o in reversed(outs) if o.result and o.result.ok), None) or ("shield" if blocked else "message-circle")
    kind = "blocked" if (blocked and not any(o.ok for o in outs)) else ("action" if called_any else "chat")
    return Result(final, ok=ok_all, icon=icon, card=card, kind=kind, extra=extra)


def open_pending_links(result: Result):
    """Extra websites from a multi-site request are opened directly, right after the first one."""
    urls = result.extra.get("open_now") or []
    if not urls:
        return

    def work():
        from Backend.integrations import Browsers
        import time
        time.sleep(0.4)
        for u in urls:
            try:
                Browsers.open_url(u, Config.get("PreferredBrowser") or None)
            except Exception:
                log.info("could not open %s", u)
            time.sleep(0.5)
    threading.Thread(target=work, daemon=True).start()
