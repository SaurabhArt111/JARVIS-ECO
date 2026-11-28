# -*- coding: utf-8 -*-
"""Web research for answers that need current facts.

    research(query) -> {"query", "results": [(title, snippet, url)], "passages": [(n, title, url, text)], "sources": [(title, url)]}

1. search      SerpAPI when a key is set, otherwise DuckDuckGo (its redirect links are unwrapped to the real pages)
2. read        the top pages are fetched in parallel (a few seconds at most) and reduced to their readable text; for "who / what is"
               questions the Wikipedia summary is added
3. pick        the passages that share the most (rarer) words with the question - instead of only the search snippets
The brain (Backend/ai/Brain.py) then answers from those passages and the chat lists the sources.
"""
import math
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, quote, unquote, urlparse
import re
import html

import requests

from Backend.core import Config
from Backend.core.Config import log

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"


def _serp(query, n=5):
    key = Config.get("SerpAPIKey")
    if not key:
        return None
    try:
        from serpapi import GoogleSearch
        res = GoogleSearch({"q": query, "num": n, "api_key": key, "engine": "google"}).get_dict()
        out = []
        for r in res.get("organic_results", [])[:n]:
            out.append((r.get("title", ""), r.get("snippet", ""), r.get("link", "")))
        return out
    except Exception as e:
        log.warning("SerpAPI failed: %s", e)
        return None


def _ddg(query, n=5):
    try:
        r = requests.post("https://html.duckduckgo.com/html/", data={"q": query},
                          headers={"User-Agent": UA}, timeout=10)
        r.raise_for_status()
        out = []
        for m in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</a>',
                             r.text, re.S):
            strip = lambda s: html.unescape(re.sub(r"<[^>]+>", "", s)).strip()
            out.append((strip(m.group(2)), strip(m.group(3)), _unwrap(html.unescape(m.group(1)))))
            if len(out) >= n:
                break
        return out
    except Exception as e:
        log.warning("DuckDuckGo search failed: %s", e)
        return []


def web_search(query, n=5):
    return _serp(query, n) or _ddg(query, n)


def _unwrap(url: str) -> str:
    """DuckDuckGo links point at duckduckgo.com/l/?uddg=<the real page>."""
    if url.startswith("//"):
        url = "https:" + url
    try:
        u = urlparse(url)
        if "duckduckgo.com" in u.netloc and u.path.startswith("/l/"):
            real = parse_qs(u.query).get("uddg", [""])[0]
            return unquote(real) or url
    except Exception:
        pass
    return url


_DROP = re.compile(r"<(script|style|noscript|svg|nav|header|footer|aside|form|iframe|template)\b.*?</\1>", re.S | re.I)


def page_text(markup: str) -> str:
    """Readable text of a web page: paragraphs, list items and headings, without menus, scripts and footers."""
    t = _DROP.sub(" ", markup or "")
    body = re.search(r"<(article|main)\b.*?</\1>", t, re.S | re.I)
    if body and len(body.group(0)) > 1500:
        t = body.group(0)
    parts = re.findall(r"<(?:p|li|h[1-3]|td|blockquote)\b[^>]*>(.*?)</(?:p|li|h[1-3]|td|blockquote)>", t, re.S | re.I)
    out = []
    for x in parts:
        x = html.unescape(re.sub(r"<[^>]+>", " ", x))
        x = re.sub(r"\s+", " ", x).strip()
        if len(x) >= 40 or (out and len(x) >= 15):
            out.append(x)
    return "\n".join(out)


def _fetch(url: str, timeout=6.0) -> str:
    try:
        with requests.get(url, headers={"User-Agent": UA, "Accept-Language": "en"}, timeout=timeout, stream=True) as r:
            if r.status_code != 200 or "html" not in r.headers.get("Content-Type", "html"):
                return ""
            raw = b""
            for chunk in r.iter_content(65536):
                raw += chunk
                if len(raw) > 1_500_000:
                    break
            return page_text(raw.decode(r.encoding or "utf-8", errors="replace"))
    except Exception:
        return ""


def _wiki(query: str) -> tuple:
    """(title, summary, url) of the best Wikipedia article for an entity question, or None."""
    try:
        j = requests.get("https://en.wikipedia.org/w/api.php", params={"action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": 1},
                         headers={"User-Agent": UA}, timeout=6).json()
        hits = j.get("query", {}).get("search", [])
        if not hits:
            return None
        title = hits[0]["title"]
        s = requests.get("https://en.wikipedia.org/api/rest_v1/page/summary/" + quote(title.replace(" ", "_")), headers={"User-Agent": UA}, timeout=6).json()
        if s.get("extract"):
            return title, s["extract"], s.get("content_urls", {}).get("desktop", {}).get("page", "https://en.wikipedia.org/wiki/" + quote(title))
    except Exception:
        return None
    return None


_STOP = set("a an the of to in on for and or is are was were be what who whom whose which when where why how does do did can could "
            "about tell me please latest current now today right this that with from by at as it its".split())


def _terms(s):
    return [w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in _STOP and len(w) > 1]


def passages(text: str, size: int = 360) -> list:
    out, cur = [], ""
    for para in (text or "").split("\n"):
        if len(cur) + len(para) > size and cur:
            out.append(cur.strip()); cur = ""
        cur += " " + para
    if cur.strip():
        out.append(cur.strip())
    return out


def best_passages(query: str, docs: list, k: int = 6) -> list:
    """docs = [(n, title, url, text)] -> the k passages that answer the query best (rarer shared words count more)."""
    q = _terms(query)
    pool = [(n, title, url, p) for n, title, url, text in docs for p in passages(text)]
    if not q or not pool:
        return pool[:k]
    df = {t: sum(1 for *_, p in pool if t in p.lower()) for t in set(q)}
    N = len(pool)

    def score(p):
        low = p.lower()
        return sum((low.count(t) > 0) * (1 + math.log(1 + low.count(t))) * math.log(1 + N / (1 + df[t])) for t in set(q)) / (1 + len(p) / 900)
    ranked = sorted(pool, key=lambda x: -score(x[3]))
    picked, per = [], {}
    for item in ranked:
        if per.get(item[0], 0) >= 2:                      # at most two passages from one page: answers from several sources
            continue
        per[item[0]] = per.get(item[0], 0) + 1
        picked.append(item)
        if len(picked) >= k:
            break
    return picked


_ENTITY = re.compile(r"^\s*(?:who|what)\s+(?:is|was|are|were)\b|\b(?:biography|history of|meaning of|definition of)\b", re.I)


def research(query: str, n: int = 6, read: int = 3) -> dict:
    results = web_search(query, n) or []
    docs = []
    urls = [u for _, _, u in results if u.startswith("http")][:read]
    if urls:
        with ThreadPoolExecutor(max_workers=len(urls)) as pool:
            texts = list(pool.map(_fetch, urls))
        for i, (u, t) in enumerate(zip(urls, texts), 1):
            title = next((ti for ti, _, uu in results if uu == u), u)
            if t:
                docs.append((i, title, u, t))
    for i, (ti, sn, u) in enumerate(results, 1):           # the snippets themselves are short passages too
        if sn:
            docs.append((i, ti, u, sn))
    if _ENTITY.search(query):
        w = _wiki(query)
        if w:
            docs.insert(0, (len(results) + 1, w[0] + " - Wikipedia", w[2], w[1]))
    picked = best_passages(query, docs)
    seen, sources = set(), []
    for _, title, url, _ in picked:
        if url not in seen:
            seen.add(url); sources.append((title, url))
    return {"query": query, "results": results, "passages": picked, "sources": sources[:5]}
