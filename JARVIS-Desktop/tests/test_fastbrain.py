"""The fast brain: instant phrases go straight to a tool (no AI); the decision model's answer is parsed into categories."""
from Backend.ai import FastBrain


class _Calls:
    def __init__(self):
        self.calls = []


def _patch(monkeypatch):
    seen = _Calls()
    from Backend.ai import Tools

    def fake(name, args, ctx):
        seen.calls.append((name, args))
        return Tools.Outcome(True, "ok", None)
    monkeypatch.setattr(Tools, "execute", fake)
    monkeypatch.setattr(FastBrain, "_agenda_text", lambda ctx, day: (seen.calls.append(("agenda", {"day": day})), FastBrain.Result("x"))[1])
    return seen


def test_instant_phrases_pick_the_right_tool(monkeypatch):
    seen = _patch(monkeypatch)
    cases = {
        "what are my reminders today": ("agenda", {"day": "today"}),
        "Jarvis, what's on tomorrow?": ("agenda", {"day": "tomorrow"}),
        "do I have anything planned for friday": ("agenda", {"day": "friday"}),
        "set volume to 40": ("system", {"action": "volume_set", "value": "40"}),
        "turn the volume down": ("system", {"action": "volume_down"}),
        "pause the music": ("media", {"action": "pause"}),
        "next song": ("media", {"action": "next"}),
        "set a timer for 5 minutes": ("timer", {"action": "start", "duration": "5 minutes"}),
        "open chrome": ("open", {"target": "chrome"}),
        "close notepad": ("close", {"app": "notepad"}),
        "take a screenshot": ("system", {"action": "screenshot"}),
        "lock my pc": ("system", {"action": "lock"}),
    }
    for text, want in cases.items():
        seen.calls.clear()
        assert FastBrain.instant(text, object()) is not None, text
        assert seen.calls == [want], (text, seen.calls)


def test_not_instant_goes_on(monkeypatch):
    seen = _patch(monkeypatch)
    for text in ("open youtube and play believer", "open chrome in split screen", "tell me about mahatma gandhi", "call mom on my phone",
                 "what is the capital of france", "open the pod bay doors please and then sing"):
        assert FastBrain.instant(text, object()) is None, text
    assert seen.calls == []


def test_time_and_date_need_nothing():
    assert FastBrain.instant("what time is it", object()).text.startswith("It's ")
    assert FastBrain.instant("what's the date today", object()).text.startswith("Today is ")


def test_parse_decision():
    assert FastBrain.parse_decision("open chrome, general tell me about mahatma gandhi") == ["open chrome", "general tell me about mahatma gandhi"]
    assert FastBrain.parse_decision("'open facebook', telegram") == ["open facebook", "open telegram"]
    assert FastBrain.parse_decision("-> realtime who won the match\n") == ["realtime who won the match"]
    assert FastBrain.parse_decision("I think you should open chrome") == []
    assert FastBrain.parse_decision("reminder 9:00pm tomorrow call mom") == ["reminder 9:00pm tomorrow call mom"]
