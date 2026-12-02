# -*- coding: utf-8 -*-
import json
from pathlib import Path

import numpy as np

from Backend.link import ear

V = json.loads((Path(__file__).resolve().parents[2] / "docs" / "tests" / "ear-vectors.json").read_text(encoding="utf-8"))


def test_ulaw_matches_shared_vectors():
    pcm = np.array(V["pcm"], dtype=np.int16)
    assert ear.ulaw_encode(pcm).hex() == V["ulaw_hex"]
    assert ear.ulaw_decode(bytes.fromhex(V["ulaw_hex"])).tolist() == V["decoded"]


def test_ulaw_round_trip_is_close():
    x = (np.sin(np.linspace(0, 60, 1600)) * 12000).astype(np.int16)
    y = ear.ulaw_decode(ear.ulaw_encode(x)).astype(np.int32)
    err = np.abs(y - x.astype(np.int32))
    assert err.max() <= 1100 and err.mean() < 200            # 8-bit log companding: small relative error
    assert len(ear.ulaw_encode(x)) == 1600
