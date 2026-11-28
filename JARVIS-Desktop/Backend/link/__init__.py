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
            from Backend import brain
            if brain.enabled():
                brain.get().vault.listeners.append(lambda ev, nid: _manager.brain_changed())
        except Exception:
            log.debug("brain sync hook failed", exc_info=True)
    except Exception:
        log.exception("JARVIS Link could not start")
        _manager = None
    return _manager


def manager():
    return _manager


def stop():
    global _manager
    if _manager is not None:
        _manager.stop()
        _manager = None


def route(text: str) -> Route:
    return _route(text, "desktop")
