# -*- coding: utf-8 -*-
"""Walls with Ear: listen live through the other device's microphone, like a one-way voice call (docs/LINK_PROTOCOL.md §11).

    "turn on the phone's mic and play it here"   -> this PC listens to the phone          (Ear.listen())
    the phone asks to listen to the PC           -> this PC streams its microphone       (Ear.on_message: ear_start)

Audio: 16 kHz mono, G.711 mu-law (8 bit), 100 ms per frame, inside the link's AES-GCM frames - directly on the Wi-Fi when both are there,
else through your JARVIS Server, which can't hear anything. The listener pings every 5 s; the source stops after 20 s without a ping, after
EarMaxMinutes (60) or when either side says stop.

Privacy rules (not switchable): the device whose microphone is on always shows it (here: the island, a notification and the tray tooltip while
it lasts); a device only streams when its own setting allows it - EarAllow = ask (default: a prompt on this PC that must be accepted within
20 s, so nobody can listen to an empty room unless you chose "allow"), allow, or off.
"""
import base64
import threading
import time
import uuid

import numpy as np

RATE = 16000
FRAME = 1600                      # 100 ms
PING_EVERY, PING_TIMEOUT = 5.0, 20.0

# ------------------------------------------------------------------------------------------------ G.711 mu-law
_BIAS, _CLIP = 0x84, 32635


def ulaw_encode(pcm: np.ndarray) -> bytes:
    x = np.asarray(pcm, dtype=np.int32)
    sign = (x < 0)
    x = np.minimum(np.abs(x), _CLIP) + _BIAS
    exp = np.floor(np.log2(np.maximum(x, 1))).astype(np.int32) - 7
    exp = np.clip(exp, 0, 7)
    mant = (x >> (exp + 3)) & 0x0F
    byte = ~((sign.astype(np.int32) << 7) | (exp << 4) | mant) & 0xFF
    return byte.astype(np.uint8).tobytes()


_DEC = None


def ulaw_decode(data: bytes) -> np.ndarray:
    global _DEC
    if _DEC is None:
        u = ~np.arange(256, dtype=np.int32) & 0xFF
        sign, exp, mant = u & 0x80, (u >> 4) & 0x07, u & 0x0F
        mag = (((mant << 3) + _BIAS) << exp) - _BIAS
        _DEC = np.where(sign != 0, -mag, mag).astype(np.int16)
    return _DEC[np.frombuffer(data, dtype=np.uint8)]


# ------------------------------------------------------------------------------------------------ sessions
class Ear:
    """Lives inside LinkManager (manager.ear). send(conn, obj) is the manager's coroutine sender; ui(event, data) notifies the GUI."""

    def __init__(self, manager, settings, ui=lambda ev, data: None, hub=lambda: None, log=None):
        self.m, self.settings, self.ui, self.hub, self.log = manager, settings, ui, hub, log
        self.source = None            # dict: sid, conn, until, last_ping, stop(Event)   (our mic -> them)
        self.sink = None              # dict: sid, conn, player, started                  (their mic -> our speakers)
        self.ask = None               # callable(peer_name) -> bool, set by the GUI (blocking, returns within ~20 s)
        self._lock = threading.Lock()

    # ============================================================ listening to the phone
    def listen(self, timeout: float = 25.0) -> dict:
        """Start hearing the phone's microphone here. Returns {"ok", "text"}."""
        c = self.m.phone()
        if c is None:
            return {"ok": False, "text": "Your phone isn't connected right now."}
        if self.sink:
            return {"ok": True, "text": "Already listening to your phone."}
        sid = uuid.uuid4().hex[:8]
        try:
            player = _Player()
        except Exception as e:
            return {"ok": False, "text": f"I couldn't open the speakers ({e})."}
        self.sink = {"sid": sid, "conn": c, "player": player, "started": time.time(), "state": "asking"}
        self.m._fire(self.m._send(c, {"t": "ear_start", "sid": sid, "rate": RATE, "codec": "ulaw"}))
        t0 = time.time()
        while time.time() - t0 < timeout:
            s = self.sink
            if not s or s["sid"] != sid:
                return {"ok": False, "text": "Your phone said no to Walls with Ear." if not s else "Stopped."}
            if s["state"] == "live":
                threading.Thread(target=self._pinger, args=(sid,), daemon=True, name="ear-ping").start()
                self.ui("ear", {"role": "listening", "state": "live", "peer": (c.peer or {}).get("name", "phone")})
                return {"ok": True, "text": "Listening to your phone's microphone. Say 'stop listening' to end it."}
            if s["state"] in ("denied", "ended"):
                why = s.get("why") or "it was refused on the phone"
                self._end_sink()
                return {"ok": False, "text": f"Walls with Ear didn't start: {why}."}
            time.sleep(0.1)
        self.stop_listening()
        return {"ok": False, "text": "Your phone didn't accept in time (Walls with Ear asks on the phone unless it is set to Allow)."}

    def stop_listening(self) -> dict:
        s = self.sink
        if not s:
            return {"ok": True, "text": "I wasn't listening to the phone."}
        self.m._fire(self.m._send(s["conn"], {"t": "ear_stop", "sid": s["sid"]}))
        self._end_sink()
        return {"ok": True, "text": "Stopped listening to your phone."}

    def _end_sink(self):
        s, self.sink = self.sink, None
        if s:
            try:
                s["player"].close()
            except Exception:
                pass
            self.ui("ear", {"role": "listening", "state": "ended"})

    def _pinger(self, sid):
        while self.sink and self.sink["sid"] == sid:
            self.m._fire(self.m._send(self.sink["conn"], {"t": "ear_ping", "sid": sid}))
            time.sleep(PING_EVERY)

    # ============================================================ messages
    async def on_message(self, conn, m):
        t, sid = m.get("t"), str(m.get("sid", ""))[:16]
        if t == "ear_start":
            self.m.loop.run_in_executor(None, self._start_source, conn, sid)
        elif t == "ear_ping":
            if self.source and self.source["sid"] == sid:
                self.source["last_ping"] = time.time()
        elif t == "ear_stop":
            if self.source and self.source["sid"] == sid:
                self.source["stop"].set()
            if self.sink and self.sink["sid"] == sid:
                self._end_sink()
        elif t == "ear_state":
            s = self.sink
            if s and s["sid"] == sid:
                s["state"], s["why"] = str(m.get("state", "")), str(m.get("why", ""))[:200]
                if s["state"] == "ended" and time.time() - s["started"] > 1:
                    self._end_sink()
        elif t == "ear_audio":
            s = self.sink
            if s and s["sid"] == sid and s["state"] == "live":
                try:
                    s["player"].feed(ulaw_decode(base64.b64decode(m.get("d", ""))))
                except Exception:
                    pass

    # ============================================================ streaming our microphone
    def _policy(self) -> str:
        v = (self.settings("EarAllow", "ask") or "ask").lower()
        return v if v in ("ask", "allow", "off") else "ask"

    def _start_source(self, conn, sid):
        name = (conn.peer or {}).get("name", "your phone")
        send = lambda obj: self.m._fire(self.m._send(conn, obj))                         # noqa: E731
        pol = self._policy()
        if pol == "off":
            send({"t": "ear_state", "sid": sid, "state": "denied", "why": "Walls with Ear is switched off on the PC (Settings > Phone link)"})
            return
        if self.source:
            send({"t": "ear_state", "sid": sid, "state": "denied", "why": "the PC's microphone is already being streamed"})
            return
        if pol == "ask":
            ok = False
            try:
                ok = bool(self.ask(name)) if self.ask else False
            except Exception:
                ok = False
            if not ok:
                send({"t": "ear_state", "sid": sid, "state": "denied", "why": "nobody accepted it on the PC"})
                return
        try:
            minutes = max(1, min(240, int(self.settings("EarMaxMinutes", "60") or 60)))
        except ValueError:
            minutes = 60
        src = {"sid": sid, "conn": conn, "until": time.time() + minutes * 60, "last_ping": time.time(), "stop": threading.Event()}
        self.source = src
        send({"t": "ear_state", "sid": sid, "state": "live"})
        self.ui("ear", {"role": "streaming", "state": "live", "peer": name})
        try:
            self._stream(src, send)
        except Exception as e:
            if self.log:
                self.log.warning("Walls with Ear stream failed: %s", e)
        finally:
            self.source = None
            send({"t": "ear_state", "sid": sid, "state": "ended"})
            self.ui("ear", {"role": "streaming", "state": "ended", "peer": name})

    def _stream(self, src, send):
        buf = []
        lock = threading.Lock()
        hub = self.hub()
        own = None

        def tap(frame):
            with lock:
                buf.append(np.asarray(frame, dtype=np.int16))

        if hub is not None and getattr(hub, "enabled", False) and getattr(hub, "state", "") not in ("off", "error"):
            hub.taps.append(tap)                       # share the one open microphone with the wake word
        else:
            from Backend.voice.Audio import _PyAudioSource
            from Backend.core import Config
            own = _PyAudioSource(Config.get("MicDevice", ""))

            def reader():
                while not src["stop"].is_set():
                    tap(own.read())
            threading.Thread(target=reader, daemon=True, name="ear-mic").start()
        seq, pending = 0, np.zeros(0, np.int16)
        try:
            while not src["stop"].is_set():
                if time.time() > src["until"] or time.time() - src["last_ping"] > PING_TIMEOUT:
                    break
                time.sleep(0.05)
                with lock:
                    if buf:
                        pending = np.concatenate([pending] + buf)
                        buf.clear()
                while len(pending) >= FRAME:
                    chunk, pending = pending[:FRAME], pending[FRAME:]
                    send({"t": "ear_audio", "sid": src["sid"], "seq": seq, "d": base64.b64encode(ulaw_encode(chunk)).decode("ascii")})
                    seq += 1
        finally:
            if hub is not None and tap in getattr(hub, "taps", []):
                hub.taps.remove(tap)
            if own is not None:
                src["stop"].set()
                time.sleep(0.1)
                own.close()

    def stop_streaming(self) -> dict:
        if self.source:
            self.source["stop"].set()
            return {"ok": True, "text": "Stopped streaming the PC's microphone."}
        return {"ok": True, "text": "The PC's microphone isn't being streamed."}

    def status(self) -> dict:
        return {"listening": bool(self.sink and self.sink.get("state") == "live"), "streaming": bool(self.source),
                "peer": ((self.source or self.sink or {}).get("conn").peer or {}).get("name", "") if (self.source or self.sink) else ""}


class _Player:
    """Plays the incoming audio with a small jitter buffer (~200 ms) so Wi-Fi hiccups don't crackle."""

    def __init__(self):
        import queue
        from Backend.voice.Audio import _acquire_portaudio, _release_portaudio
        pyaudio, self.pa = _acquire_portaudio()                 # shared with the microphone (one PortAudio for the whole app)
        self.q = queue.Queue(maxsize=50)
        try:
            self.stream = self.pa.open(format=pyaudio.paInt16, channels=1, rate=RATE, output=True, frames_per_buffer=FRAME // 2)
        except Exception:
            _release_portaudio()
            raise
        self.alive = True
        threading.Thread(target=self._run, daemon=True, name="ear-play").start()

    def feed(self, pcm: np.ndarray):
        try:
            self.q.put_nowait(pcm.tobytes())
        except Exception:
            pass                                   # more than 5 s behind: drop rather than lag further

    def _run(self):
        primed = False
        while self.alive:
            if not primed and self.q.qsize() < 2:
                time.sleep(0.05)
                continue
            primed = True
            try:
                data = self.q.get(timeout=1.0)
            except Exception:
                primed = False
                continue
            try:
                self.stream.write(data)
            except Exception:
                break

    def close(self):
        self.alive = False
        try:
            self.stream.stop_stream(); self.stream.close()
        except Exception:
            pass
        try:
            from Backend.voice.Audio import _release_portaudio
            _release_portaudio()
        except Exception:
            pass
