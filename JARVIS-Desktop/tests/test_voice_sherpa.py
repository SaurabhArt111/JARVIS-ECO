# -*- coding: utf-8 -*-
"""Fast offline voice (Backend/voice/Sherpa.py). The round-trip test needs the real models: set JARVIS_VOICE_MODELS to a folder holding the
unpacked kws / moonshine / piper packs (it is skipped otherwise)."""
import os
from pathlib import Path

import numpy as np
import pytest

from Backend.voice import Sherpa

MODELS = os.environ.get("JARVIS_VOICE_MODELS", "")


def test_keywords_text_is_valid_for_every_sensitivity():
    for level in ("low", "medium", "high"):
        txt = Sherpa.keywords_text(sensitivity=level)
        lines = [l for l in txt.splitlines() if l]
        assert len(lines) == len(Sherpa.KEYWORD_TOKENS)
        for l in lines:
            assert l.startswith("▁") and " :" in l and " #" in l and " @" in l


def test_required_ids_follow_settings(monkeypatch):
    vals = {"FastSTTModel": "base", "JarvisVoice": "ryan"}
    monkeypatch.setattr(Sherpa.Config, "get", lambda k, d="": vals.get(k, d))
    ids = Sherpa.required_ids()
    assert Sherpa.KWS.id in ids and "voice:asr:moonshine-base" in ids
    if Sherpa.tts_supported():
        assert "voice:tts:ryan" in ids
    vals["FastSTTModel"] = "nonsense"
    assert "voice:asr:moonshine-tiny" in Sherpa.required_ids()


def test_packs_are_registered_as_components():
    from Backend.addons import Components as C
    for p in [Sherpa.KWS, *Sherpa.ASR.values(), *Sherpa.VOICES.values()]:
        comp = C.manager.get(p.id)
        assert comp is not None and comp.group == "Voice"
        ver, files = comp.resolve()
        assert files[0][0].startswith("https://github.com/k2-fsa/sherpa-onnx/releases/download/")


def test_kws_without_model_is_harmless(monkeypatch):
    monkeypatch.setattr(Sherpa, "_dir", lambda p: None)
    k = Sherpa.Kws()
    assert k.start() is False
    assert k.process(np.zeros(512, np.int16)) is False


@pytest.mark.skipif(not MODELS or Sherpa.lib() is None or not Sherpa.tts_supported(), reason="needs JARVIS_VOICE_MODELS and sherpa-onnx < 2")
def test_round_trip_voice_wake_and_recognition(monkeypatch, tmp_path):
    root = Path(MODELS)
    find = lambda marker: next(root.rglob(marker)).parent                                   # noqa: E731
    dirs = {Sherpa.KWS.id: find(Sherpa.KWS.marker), Sherpa.ASR["tiny"].id: find("encode.int8.onnx"), Sherpa.VOICES["alan"].id: find(Sherpa.VOICES["alan"].marker)}
    monkeypatch.setattr(Sherpa, "_dir", lambda p: dirs.get(p.id))
    monkeypatch.setattr(Sherpa.Config, "DATA_DIR", tmp_path)
    x, sr = Sherpa.synth("Hey Jarvis, play the fourth song by Alan Walker.")
    y = np.interp(np.linspace(0, len(x) - 1, int(len(x) * 16000 / sr)), np.arange(len(x)), x).astype(np.float32)
    pcm = (y * 32767).astype(np.int16)
    assert "alan walker" in Sherpa.transcribe(pcm.tobytes()).lower()
    k = Sherpa.Kws()
    assert k.start()
    padded = np.concatenate([pcm, np.zeros(8000, np.int16)])
    assert any(k.process(padded[i:i + 512]) for i in range(0, len(padded), 512))
    assert k.last in ("hey_jarvis", "jarvis")
    # ordinary speech must not wake it
    x, sr = Sherpa.synth("The weather in London was cold yesterday, so we stayed at home.")
    y = np.interp(np.linspace(0, len(x) - 1, int(len(x) * 16000 / sr)), np.arange(len(x)), x)
    pcm = (y * 32767).astype(np.int16)
    k2 = Sherpa.Kws(); k2.start()
    assert not any(k2.process(pcm[i:i + 512]) for i in range(0, len(pcm), 512))
    wav = Sherpa.synth_to_wav("Done.", tmp_path / "a.wav")
    assert wav.stat().st_size > 2000
