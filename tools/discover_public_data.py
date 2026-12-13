"""Find public data a cinema site serves to plain, honestly-identified HTTP requests (no browser, no disguise):
reads robots.txt, the page HTML and its own script bundles, lists data endpoints they reference, and tries the
showtime/seat-looking ones that robots.txt allows. Reports status, content type and a sample of the JSON keys.

Usage: python tools/discover_public_data.py https://ksa.voxcinemas.com/movies/avengers-doomsday?d=20261219 [--out f.json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
import urllib.robotparser
from urllib.parse import urljoin, urlsplit

UA = "NawaDiag/1.0 (personal assistant; public data check)"


def get(url, accept="*/*", limit=3_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.headers.get("content-type", ""), r.read(limit).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("content-type", "") if e.headers else "", ""
    except Exception as e:
        return None, "", f"ERROR {type(e).__name__}: {e}"


def keys_sample(txt):
    try:
        d = json.loads(txt)
    except Exception:
        return None
    def walk(x, depth=0):
        if depth > 3:
            return []
        if isinstance(x, dict):
            return list(x.keys())[:15] + [k for v in list(x.values())[:3] for k in walk(v, depth + 1)]
        if isinstance(x, list) and x:
            return walk(x[0], depth + 1)
        return []
    return sorted(set(walk(d)))[:40]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    u = urlsplit(a.url)
    base = f"{u.scheme}://{u.netloc}"
    rp = urllib.robotparser.RobotFileParser(base + "/robots.txt")
    try:
        rp.read()
    except Exception:
        pass
    rep = {"url": a.url, "robots_allows_page": rp.can_fetch(UA, a.url)}
    st, ct, html = get(a.url, "text/html")
    rep["page"] = {"status": st, "type": ct, "bytes": len(html)}
    print("page", st, ct, len(html))
    inline = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S | re.I)
    srcs = [urljoin(a.url, s) for s in re.findall(r'<script[^>]+src="([^"]+)"', html, re.I)]
    srcs = [s for s in srcs if urlsplit(s).netloc == u.netloc][:15]
    texts = ["\n".join(inline)]
    for s in srcs:
        st2, _, js = get(s, limit=4_000_000)
        print("script", st2, s[:100], len(js))
        texts.append(js)
    blob = "\n".join(texts)
    cands = set()
    for m in re.findall(r"""["'`](/(?:api|[a-z\-]*api|ajax|json|services?|data|booking|seats?|sessions?|showtimes?)[A-Za-z0-9_\-/{}.$]*?)["'`?]""", blob, re.I):
        cands.add(m)
    for m in re.findall(r"""["'`](https?://[A-Za-z0-9.\-]+/(?:api|v\d)[A-Za-z0-9_\-/{}.$]*)["'`?]""", blob):
        cands.add(m)
    rep["endpoints_referenced"] = sorted(cands)[:150]
    print(f"{len(cands)} endpoint patterns referenced")
    tried = []
    for c in sorted(cands):
        if "{" in c or "$" in c or not re.search(r"session|showtime|seat|film|movie|cinema|schedule|price|ticket", c, re.I):
            continue
        full = urljoin(base, c)
        if not rp.can_fetch(UA, full):
            tried.append({"url": full, "skipped": "disallowed by robots.txt"})
            continue
        st3, ct3, body = get(full, "application/json")
        tried.append({"url": full, "status": st3, "type": ct3, "bytes": len(body), "json_keys": keys_sample(body)})
        print("try", st3, ct3[:30], full[:110])
        if len(tried) >= 25:
            break
    rep["tried"] = tried
    if a.out:
        json.dump(rep, open(a.out, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        print("saved", a.out)


if __name__ == "__main__":
    main()
