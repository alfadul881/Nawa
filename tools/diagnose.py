"""Root-cause diagnosis for a site that fails in Nawa: runs the same URL through every layer and route and reports
where it breaks (DNS, TCP, TLS/ALPN, HTTP/1.1 vs HTTP/2, browser engine, headless vs headed, automated vs a normal
browser). Read-only page loads only; no logins, no forms, no evasion settings.

Usage:  python tools/diagnose.py URL [URL ...] [--normal-chrome] [--out acceptance/diag-<name>.json]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import http.client
from urllib.parse import urlsplit

BLOCK_RE = re.compile(r"attention required|you have been blocked|access denied|just a moment|checking your browser|"
                      r"request unsuccessful|incapsula|reference #\d|error 1020|pardon our interruption", re.I)
INTERESTING = ("server", "cf-ray", "cf-mitigated", "cf-cache-status", "x-akamai-transformed", "akamai-grn",
               "x-cache", "via", "x-iinfo", "x-cdn", "set-cookie", "content-type", "alt-svc", "location")


def _hdrs(h) -> dict:
    out = {}
    for k, v in (h.items() if hasattr(h, "items") else h):
        k = k.lower()
        if k in INTERESTING:
            out[k] = (v[:120] + "…") if k == "set-cookie" and len(v) > 120 else v[:200]
            if k == "set-cookie":  # cookie names only (e.g. _abck/bm_sz = Akamai Bot Manager, __cf_bm = Cloudflare)
                out[k] = ";".join(sorted(set(re.findall(r"(?:^|,\s*)([A-Za-z0-9_\-]+)=", v))))
    return out


def layer_dns(host):
    t = time.time()
    try:
        ips = sorted({a[4][0] for a in socket.getaddrinfo(host, 443)})
        return {"ok": True, "ips": ips, "ms": round((time.time() - t) * 1000)}
    except Exception as e:
        return {"ok": False, "error": repr(e)}


def layer_tls(host):
    t = time.time()
    try:
        ctx = ssl.create_default_context()
        ctx.set_alpn_protocols(["h2", "http/1.1"])
        with socket.create_connection((host, 443), timeout=10) as raw:
            tcp_ms = round((time.time() - t) * 1000)
            with ctx.wrap_socket(raw, server_hostname=host) as s:
                cert = s.getpeercert()
                return {"ok": True, "tcp_ms": tcp_ms, "tls": s.version(), "alpn": s.selected_alpn_protocol(),
                        "cipher": s.cipher()[0], "issuer": dict(x[0] for x in cert.get("issuer", ())).get("organizationName"),
                        "ms": round((time.time() - t) * 1000)}
    except Exception as e:
        return {"ok": False, "error": repr(e)}


def layer_http11(url, ua):
    u = urlsplit(url)
    t = time.time()
    try:
        c = http.client.HTTPSConnection(u.hostname, timeout=15)
        c.request("GET", (u.path or "/") + (("?" + u.query) if u.query else ""),
                  headers={"User-Agent": ua, "Accept": "text/html,*/*", "Accept-Language": "en-US,en;q=0.9,ar;q=0.8"})
        r = c.getresponse()
        body = r.read(400000).decode("utf-8", "replace")
        title = (re.search(r"<title[^>]*>(.*?)</title>", body, re.S | re.I) or [None, ""])[1].strip()[:100]
        return {"ok": True, "status": r.status, "headers": _hdrs(r.getheaders()), "title": title, "bytes": len(body),
                "blocked_text": bool(BLOCK_RE.search(body[:20000])), "ms": round((time.time() - t) * 1000)}
    except Exception as e:
        return {"ok": False, "error": repr(e)[:300]}


def layer_curl(url, version):
    exe = shutil.which("curl.exe") or shutil.which("curl")
    if not exe:
        return {"ok": False, "error": "curl not installed"}
    flag = {"h2": "--http2", "h1": "--http1.1"}[version]
    try:
        p = subprocess.run([exe, "-sS", flag, "-o", os.devnull, "-w", "%{http_code} %{http_version} %{time_total}",
                            "--max-time", "20", url], capture_output=True, text=True, timeout=30)
        return {"ok": p.returncode == 0, "out": p.stdout.strip(), "error": p.stderr.strip()[:300], "rc": p.returncode}
    except Exception as e:
        return {"ok": False, "error": repr(e)}


async def layer_browser(pw, url, engine, channel=None, headless=True, mobile=False):
    t = time.time()
    name = f"{engine}{'/' + channel if channel else ''}{'/mobile' if mobile else ''}/{'headless' if headless else 'headed'}"
    b = None
    try:
        bt = getattr(pw, engine)
        kw = {"headless": headless}
        if channel:
            kw["channel"] = channel
        b = await bt.launch(**kw)
        ctx_kw = dict(pw.devices["Pixel 7"]) if mobile else {}
        ctx_kw.pop("default_browser_type", None)
        ctx = await b.new_context(**ctx_kw)
        page = await ctx.new_page()
        resp, err = None, None
        try:
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=25000)
            await page.wait_for_timeout(5000)
        except Exception as e:
            err = str(e).split("\n")[0][:300]
        text = ""
        try:
            text = await page.evaluate("document.body ? document.body.innerText : ''")
        except Exception:
            pass
        h = {}
        try:
            h = _hdrs(await resp.all_headers()) if resp else {}
        except Exception:
            pass
        return {"route": name, "ok": err is None and bool(resp) and resp.status < 400 and not BLOCK_RE.search(text[:3000]),
                "status": resp.status if resp else None, "error": err, "headers": h,
                "title": (await page.title())[:100] if not err else "", "text_chars": len(text),
                "blocked_text": bool(BLOCK_RE.search(text[:3000])), "final_url": page.url[:200],
                "ms": round((time.time() - t) * 1000)}
    except Exception as e:
        return {"route": name, "ok": False, "error": f"launch failed: {str(e).splitlines()[0][:200]}"}
    finally:
        if b:
            await b.close()


def normal_chrome(url, shot):
    """A normal Chrome window (no automation, no debugging port, fresh profile) opened on the URL, screenshotted after
    20 s: tells automation-specific refusals apart from network/IP-level ones."""
    if platform.system() != "Windows":
        return {"ok": False, "error": "normal-chrome check implemented for Windows only"}
    exe = next((p for p in [os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
                            os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
                            os.path.expandvars(r"%LocalAppData%\Google\Chrome\Application\chrome.exe")] if os.path.exists(p)), None)
    if not exe:
        return {"ok": False, "error": "Chrome not found"}
    prof = tempfile.mkdtemp(prefix="nawa-diag-")
    p = subprocess.Popen([exe, f"--user-data-dir={prof}", "--no-first-run", "--no-default-browser-check", "--new-window", url])
    time.sleep(20)
    ps = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing;"
          "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds;$i=New-Object System.Drawing.Bitmap $b.Width,$b.Height;"
          "$g=[System.Drawing.Graphics]::FromImage($i);$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size);"
          f"$i.Save('{shot}',[System.Drawing.Imaging.ImageFormat]::Png)")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=30)
    p.terminate()
    return {"ok": True, "screenshot": shot, "note": "read the screenshot: site content = normal browsers get in"}


def verdict(r) -> str:
    b = {x["route"]: x for x in r["browsers"]}
    any_ok = [k for k, v in b.items() if v.get("ok")]
    h1 = r["http11_browser_ua"]
    if not r["dns"]["ok"]:
        return "DNS: the name does not resolve from this network."
    if not r["tls"]["ok"]:
        return "TCP/TLS: cannot connect or negotiate TLS from this network (network/ISP/firewall/antivirus)."
    if h1.get("ok") and h1.get("status") in (401, 403, 429) or any(v.get("status") in (403, 429) for v in b.values()):
        cdn = json.dumps(h1.get("headers", {})) + json.dumps([v.get("headers") for v in b.values()])
        who = "Cloudflare" if "cf-ray" in cdn else "Akamai" if ("akamai" in cdn.lower() or "_abck" in cdn) else "the site's CDN"
        if any_ok:
            return f"Explicit refusal by {who} for some routes only ({', '.join(any_ok)} got in): refusal depends on the client."
        return f"Explicit refusal (HTTP 403/429) by {who} for every route from this network: an access control, not a technical fault."
    h2_err = [k for k, v in b.items() if v.get("error") and re.search(r"HTTP2|NET_RESET|PROTOCOL", v["error"] or "")]
    if h2_err and any_ok:
        return (f"Protocol resets on {', '.join(h2_err)} while {', '.join(any_ok)} load: client-specific stream resets "
                "(a CDN bot-management response or an engine incompatibility; compare the normal-Chrome screenshot).")
    if h2_err and not any_ok:
        return "Protocol resets for every browser route: network path or the site's edge resets these clients."
    if any_ok:
        return f"Loads via: {', '.join(any_ok)}."
    return "No route loaded the page; see per-route errors."


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("urls", nargs="+")
    ap.add_argument("--normal-chrome", action="store_true")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    from playwright.async_api import async_playwright
    chrome_ua = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36")
    report = {"when": time.strftime("%Y-%m-%d %H:%M:%S"), "platform": platform.platform(), "results": []}
    async with async_playwright() as pw:
        for url in a.urls:
            host = urlsplit(url).hostname
            r = {"url": url, "dns": layer_dns(host), "tls": layer_tls(host),
                 "http11_honest_ua": layer_http11(url, "NawaDiag/1.0 (site diagnosis)"),
                 "http11_browser_ua": layer_http11(url, chrome_ua),
                 "curl_h2": layer_curl(url, "h2"), "curl_h1": layer_curl(url, "h1"), "browsers": []}
            routes = [("chromium", None, True, False), ("chromium", "chrome", True, False), ("chromium", "chrome", False, False),
                      ("chromium", "chrome", False, True), ("firefox", None, False, False), ("webkit", None, True, False)]
            for engine, ch, hl, mob in routes:
                r["browsers"].append(await layer_browser(pw, url, engine, ch, hl, mob))
            if a.normal_chrome:
                shot = os.path.abspath(f"diag-normal-chrome-{host}-{len(report['results'])}.png")
                r["normal_chrome"] = normal_chrome(url, shot)
            r["verdict"] = verdict(r)
            report["results"].append(r)
            print(f"\n== {url}\n   {r['verdict']}")
            for x in r["browsers"]:
                print(f"   {x['route']:<36} {'OK ' if x.get('ok') else 'BAD'} status={x.get('status')} "
                      f"{(x.get('error') or x.get('title') or '')[:90]}")
            print(f"   http1.1(browser UA) {r['http11_browser_ua'].get('status')}  curl h2: {r['curl_h2'].get('out') or r['curl_h2'].get('error')}"
                  f"  curl h1: {r['curl_h1'].get('out') or r['curl_h1'].get('error')}  alpn={r['tls'].get('alpn')}")
    if a.out:
        with open(a.out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=1)
        print("\nsaved", a.out)


if __name__ == "__main__":
    asyncio.run(main())
