# -*- coding: utf-8 -*-
"""Jarvis' brain: one entry point for everything you say or type.

    think(text, ctx) -> Result

    1. UNDERSTAND  the Quick model on this PC reads the request (Interpreter) - about a second, works offline, fixes speech slips.
    2. ACT         commands run straight away through the tools (open, volume, reminders, windows ...); several in one sentence are fine.
    3. TALK        conversation goes to the best AI available right now: the cloud when you're online and a key is set (quicker, smarter),
                   otherwise the bigger local model, otherwise the Quick one. Search questions are searched first, then answered.
    4. HARD WORK   long writing, planning or anything the Quick model is unsure about goes to the full agent (tool calling, several steps) -
                   cloud first in auto mode, the bigger local model offline.

Switching is automatic: no local AI yet -> the cloud agent does everything; no internet -> everything stays local; a provider failing -> the next.
The very last resort (no AI at all) is the offline phrase parser in Backend/ai/Skills.py, which the Engine uses when this raises LLM.LLMError.
"""
import time

from Backend.ai import Agent, Chatbot, Interpreter, LLM, Tools, Understand
from Backend.core import Context
from Backend.core.Config import log
from Backend.core.Result import Result

INFO_ANSWERED = {"web_search"}          # results that need putting into words by the conversation model


def _quick_ok() -> bool:
    return LLM.mode() != "cloud" and Interpreter.available()


def think(text: str, ctx, on_step=None, world: str = "") -> Result:
    world = world or Context.block(ctx.scheduler, ctx.dialog)
    if _quick_ok():
        t0 = time.time()
        intent = None
        try:
            intent = Interpreter.read(text, Chatbot.recent(4))
        except Exception as e:                     # engine starting / unreadable answer: the agent takes over
            log.info("command reader unavailable (%s) - using the agent", e)
        if intent is not None:
            log.info("understood in %.2fs as %s", time.time() - t0, intent.kind)
            if intent.is_command and not any(Interpreter.missing_required(t, a) for t, a in intent.calls):
                return _act(text, intent, ctx, on_step, world)
            if intent.kind == "search":
                return _act(text, intent, ctx, on_step, world)
            if intent.kind == "chat":
                return converse(text, ctx, world, on_step)
    return agent(text, ctx, on_step, world)


def agent(text, ctx, on_step=None, world=""):
    """The full tool-calling loop (Backend/ai/Agent.py). Raises LLM.LLMError when no AI can be reached."""
    res = Agent.run(text, ctx, on_step=on_step, world=world)
    return res


def _act(text, intent, ctx, on_step, world) -> Result:
    # understand first: every proposed action is checked against the request's own words (times, the reminder / task / note text)
    calls = []
    for tool, args in intent.calls:
        args, question = Understand.ground(tool, args, text)
        if question:
            return _ask(text, question, intent, ctx, on_step, world)
        calls.append((tool, args))
    outs = []
    for tool, args in calls:
        if on_step:
            try:
                on_step(Agent._label(tool, args), tool)
            except Exception:
                pass
        o = Tools.execute(tool, args, ctx)
        log.info("tool %s %s -> ok=%s | %s", tool, args, o.ok, o.text[:140].replace("\n", " "))
        outs.append((tool, o))
    needs_words = [(t, o) for t, o in outs if t in INFO_ANSWERED and o.ok]
    if needs_words:
        reply = _answer_from(text, [o for _, o in needs_words], world)
    else:
        reply = _confirm(outs)
    res = Agent._compose(reply, [o for _, o in outs], True)
    if needs_words:
        res.kind = "chat"
    if reply.rstrip().endswith("?"):
        res.extra["expect_reply"] = True
    return res


def _ask(text, question, intent, ctx, on_step, world) -> Result:
    """Something essential is missing: ask, and finish the same request with the answer (instead of guessing)."""
    dlg = getattr(ctx, "dialog", None)
    if dlg is not None:
        def answer(raw, c):
            return _act(f"{text} {raw}", intent, c, on_step, world)
        dlg.ask(answer, label="detail", ttl=90)
    res = Result(question, icon="help-circle", kind="chat")
    res.extra["expect_reply"] = True
    return res


def _confirm(outs) -> str:
    """What happened, in Jarvis' words: the tools already describe their outcome as a sentence ('Opening Chrome.', 'Volume set to 40%.')."""
    parts = []
    for tool, o in outs:
        t = (o.result.text if (o.result and o.result.text) else o.text).strip()
        if t.startswith("BLOCKED for safety: "):
            t = t[len("BLOCKED for safety: "):]
        if t and t not in parts:
            parts.append(t if t[-1] in ".!?" else t + ".")
    return " ".join(parts) or "Done."


def _answer_from(text, outs, world) -> str:
    """Search results -> a short spoken answer (cloud when online, else local)."""
    material = "\n\n".join(o.text for o in outs)[:6000]
    msgs = [{"role": "system", "content": Chatbot.system_prompt(world) + "\n\nANSWER FROM THE WEB RESEARCH BELOW:\n"
             "- Start with the direct answer in one sentence; add one or two useful details (names, numbers, dates).\n"
             "- For anything that changes over time say how recent it is (\"as of ...\").\n"
             "- If the passages disagree or don't answer it, say so plainly - never make facts up.\n"
             "- Do not mention 'passages', [numbers] or links (the sources are listed under your answer).\n\n" + material},
            {"role": "user", "content": text}]
    try:
        return Chatbot.clean(LLM.chat(msgs, temperature=0.4, max_tokens=350, timeout=25, role="chat"))
    except LLM.LLMError:
        first = outs[0].text.split("\n")[1:3]
        return ("Here's what I found: " + " ".join(l.lstrip("- ") for l in first)) if first else "I searched, but couldn't put an answer together."


def converse(text, ctx, world="", on_step=None) -> Result:
    """Conversation with memory. If the answer claims it did something (it can't - it only talks), the agent handles the request instead."""
    ans = Chatbot.ChatBot(text, world)
    if Context.claims_action(ans):
        log.info("chat answer claimed an action: %r - handing the request to the agent", ans[:100])
        try:
            return agent(text, ctx, on_step, world)
        except LLM.LLMError:
            return Result(Context.HONEST_FALLBACK, ok=False, icon="help-circle", kind="chat")
    res = Result(ans, icon="message-circle", kind="chat")
    if ans.rstrip().endswith("?"):
        res.extra["expect_reply"] = True
    return res
