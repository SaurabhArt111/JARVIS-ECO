# -*- coding: utf-8 -*-
"""JARVIS Link: PC <-> phone (docs/LINK_PROTOCOL.md).

    from Backend import link
    link.start(engine)          # main.py, once the Engine exists (Settings: LinkEnabled)
    link.manager()              # the LinkManager (None when off)
    link.route(text)            # where a request should run: Route("phone", "call Mom", "capability") ...

Settings: LinkEnabled (On), LinkPort (47800), LinkRelayURL, LinkRelayToken (sealed), LinkClipboardSync (On), LinkMirrorNotifications (On),
LinkAutoAcceptFiles (On), LinkFilesDir (Downloads\\JARVIS).
"""
from Backend.link.handoff import Route, route as _route

_manager = None
phone_asking = 0.0          # v5.9: until when the phone waits for the answer to its question (Engine sends the next reply there)
_host = None


def start(engine):
    global _manager, _host
    from Backend.core import Config, Secrets
    from Backend.core.Config import DATA_DIR, log
    if _manager is not None or not Config.flag("LinkEnabled", True):
        return _manager
    try:
        from Backend.link.host import DesktopHost
        from Backend.link.linkmanager import LinkManager
        from Backend.link.store import LinkStore
        store = LinkStore(DATA_DIR / "Link" / "link.json", kind="desktop", name=Config.get("LinkDeviceName", "") or None,
                          protect=Secrets.protect, unprotect=lambda v: Secrets.unprotect(v) if Secrets.is_sealed(v) else v)
        _host = DesktopHost(engine)
        try:
            port = int(Config.get("LinkPort", "47800") or 47800)
        except ValueError:
            port = 47800
        _manager = LinkManager(store, _host, settings=Config.get, log=log, port=port)
        _host.manager = _manager
        _manager.start()
        try:
            from Backend.link import nearby                      # v5.9.7: the phone nearby over Bluetooth (opt-in)
            nearby.start(store, engine)
        except Exception:
            log.debug("nearby start failed", exc_info=True)
        try:
            from Backend import brain
            if brain.enabled():
                brain.get().vault.listeners.append(lambda ev, nid: _manager.brain_changed())
        except Exception:
            log.debug("brain sync hook failed", exc_info=True)
    except ImportError as e:
        # The usual reason the phone "never connects": websockets / cryptography are not installed in this Python. Say so loudly and try to fix it.
        global start_error
        start_error = f"missing package: {e.name or e}"
        log.error("JARVIS Link could not start: %s. Run: pip install websockets cryptography", start_error)
        _manager = None
        _self_heal(engine, e)
    except Exception as e:
        start_error = f"{e.__class__.__name__}: {e}"
        log.exception("JARVIS Link could not start")
        _manager = None
    return _manager


start_error = ""


def _self_heal(engine, err):
    """Running from source: install the missing package in the background, then start the link. (The packaged .exe bundles them.)"""
    import sys
    import threading
    from Backend.core.Config import log
    try:
        engine.notify.emit("warn", "Phone link is off", f"A Python package is missing ({getattr(err, 'name', '') or err}). Installing it now…")
    except Exception:
        pass
    if getattr(sys, "frozen", False):
        return

    def go():
        import subprocess
        global start_error
        try:
            subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "websockets>=12", "cryptography>=42"], timeout=300,
                           creationflags=0x08000000 if sys.platform == "win32" else 0)
            import importlib
            importlib.invalidate_caches()
            start_error = ""
            if start(engine) is not None:
                engine.notify.emit("success", "Phone link is on", "The missing package was installed. Your phone can connect now.")
        except Exception:
            log.exception("could not install the link packages")
            try:
                engine.notify.emit("error", "Phone link is off", "Run this once in a terminal: pip install websockets cryptography")
            except Exception:
                pass
    threading.Thread(target=go, daemon=True, name="link-self-heal").start()


def manager():
    return _manager


def stop():
    global _manager
    if _manager is not None:
        _manager.stop()
        _manager = None


def route(text: str) -> Route:
    return _route(text, "desktop")
