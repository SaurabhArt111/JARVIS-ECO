# -*- coding: utf-8 -*-
"""The offline wake word ("Hey Jarvis") with nothing but ONNX Runtime.

The openWakeWord project (https://github.com/dscripka/openWakeWord, Apache-2.0 code; its pre-trained models are CC BY-NC-SA 4.0) runs three
tiny ONNX networks: audio -> mel spectrogram -> speech embedding -> "is it the wake word?". Its Python package also pulls in scikit-learn and
SciPy (about 150 MB) for features Jarvis never uses - and that pair is what crashed every .exe build ("Isolated subprocess crashed while
importing package 'openwakeword'", exit code 3221225477). This module does the same streaming maths as openwakeword 0.5.1
(utils.AudioFeatures._streaming_features + Model.predict, for 80 ms steps) with onnxruntime alone; tests/test_wake.py checks the scores
against the real package.

    OnnxWakeWord(mel_path, embedding_path, {"hey_jarvis": path}).predict(chunk_1280_int16) -> {"hey_jarvis": score 0..1}

The three model files (about 3.7 MB) are a downloadable component ("Offline wake word" on the Local AI page); a model file of your own at
Frontend/Voice/jarvis.onnx replaces "hey jarvis".
"""
from collections import deque
from pathlib import Path

import numpy as np

CHUNK = 1280                   # 80 ms at 16 kHz
RELEASE = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/"
FILES = ("melspectrogram.onnx", "embedding_model.onnx", "hey_jarvis_v0.1.onnx")


class OnnxWakeWord:
    def __init__(self, mel_path, emb_path, models: dict, threads: int = 1, seed=None):
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.inter_op_num_threads = threads
        so.intra_op_num_threads = threads
        prov = ["CPUExecutionProvider"]
        self.mel = ort.InferenceSession(str(mel_path), sess_options=so, providers=prov)
        self.emb = ort.InferenceSession(str(emb_path), sess_options=so, providers=prov)
        self.models = {n: ort.InferenceSession(str(p), sess_options=so, providers=prov) for n, p in models.items()}
        self.inputs = {n: m.get_inputs()[0].shape[1] for n, m in self.models.items()}
        self.reset(seed)

    def reset(self, seed=None):
        rng = np.random if seed is None else np.random.RandomState(seed)
        self.raw = np.zeros(0, dtype=np.int16)                     # the last 10 s of audio
        self.melbuf = np.ones((76, 32))                            # n_frames x 32 mel bands
        self.feat = self._embeddings(rng.randint(-1000, 1000, 16000 * 4).astype(np.int16))
        self.history = {n: deque(maxlen=30) for n in self.models}

    def _mel(self, x):
        x = np.asarray(x, dtype=np.int16)[None, :].astype(np.float32)
        return np.squeeze(self.mel.run(None, {"input": x})[0]) / 10 + 2

    def _embeddings(self, x):
        spec = self._mel(x)
        windows = [spec[i:i + 76] for i in range(0, spec.shape[0], 8) if spec[i:i + 76].shape[0] == 76]
        batch = np.expand_dims(np.array(windows), axis=-1).astype(np.float32)
        return self.emb.run(None, {"input_1": batch})[0].squeeze()

    def predict(self, chunk) -> dict:
        """One 80 ms step (exactly 1280 int16 samples). Returns the score of every model."""
        chunk = np.asarray(chunk, dtype=np.int16)
        if chunk.shape[0] != CHUNK:
            raise ValueError("predict() takes exactly 1280 samples (80 ms)")
        self.raw = np.concatenate((self.raw, chunk))[-16000 * 10:]
        self.melbuf = np.vstack((self.melbuf, self._mel(self.raw[-CHUNK - 160 * 3:])))[-10 * 97:]
        x = self.melbuf[-76:].astype(np.float32)[None, :, :, None]
        if x.shape[1] == 76:
            self.feat = np.vstack((self.feat, self.emb.run(None, {"input_1": x})[0].squeeze()))[-120:]
        out = {}
        for n, m in self.models.items():
            f = self.feat[-int(self.inputs[n]):, :][None, ].astype(np.float32)
            score = float(m.run(None, {m.get_inputs()[0].name: f})[0][0][0])
            if len(self.history[n]) < 5:                            # the first few steps are warm-up (as in openwakeword)
                score = 0.0
            self.history[n].append(score)
            out[n] = score
        return out


def find_models(component_dir=None) -> dict:
    """Paths of the three model files: the downloaded component, else an installed openwakeword package's own copies (found without
    importing it), else {}."""
    import importlib.util
    places = []
    if component_dir:
        places.append(Path(component_dir))
    try:
        spec = importlib.util.find_spec("openwakeword")
        if spec and spec.origin:
            places.append(Path(spec.origin).parent / "resources" / "models")
    except (ImportError, ValueError):
        pass
    for d in places:
        if all((d / f).is_file() for f in FILES):
            return {"mel": d / FILES[0], "emb": d / FILES[1], "hey_jarvis": d / FILES[2]}
    return {}
