#!/usr/bin/env python3
"""Weekly LibreTV source-list updater.

- loads the current subscription as the baseline
- fetches a set of community LibreTV source lists as candidates
- screens out adult-only sources and dead/unrelated APIs
- adds new working CMS VOD sources, keeps the curated live sources
- publishes libretv-sources.json + reports/last-run.json

Runs on GitHub Actions (stdlib only); the network location is the runner, so
search relevance is the main gate and m3u8 reachability is recorded but not
used to reject a source.
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "libretv-sources.json")
REPORT = os.path.join(ROOT, "reports", "last-run.json")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
if os.environ.get("LIBRETV_INSECURE_TLS") == "1":
    SSL_CTX = ssl._create_unverified_context()
else:
    try:
        import certifi as _certifi  # type: ignore
        SSL_CTX = ssl.create_default_context(cafile=_certifi.where())
    except Exception:
        SSL_CTX = ssl.create_default_context()

MAX_SOURCES = 40  # keep search reliable (47+ concurrent sources started timing out)

SOURCE_LISTS = [
    "https://raw.githubusercontent.com/loloshilele/libretv-sources/main/dist/libretv-sources.json",
    "https://raw.githubusercontent.com/erxuw196/libretv-sources/main/libretv-sources.json",
    "https://raw.githubusercontent.com/rss1126/libretv-sources/main/libretv-sources.json",
    "https://raw.githubusercontent.com/Biita/LibreTV_SourceList/main/libretv_sources.json",
    "https://raw.githubusercontent.com/haojun19980728-prog/libretv-source-list/main/libretv-sources.json",
    "https://raw.githubusercontent.com/Y-Z-Z-BEST/libretv-sources/main/sources-1.json",
    "https://raw.githubusercontent.com/PacteraSunChao/libretv-sources/main/output/a.json",
    "https://raw.githubusercontent.com/NerRoshwin/libretv-sources/main/sources.json",
    "https://raw.githubusercontent.com/GalaxyAroundingly/libretv-sources/main/libretv-sources.json",
    "https://raw.githubusercontent.com/muzhi621/libretv-sources/main/libretv-sources.json",
    "https://raw.githubusercontent.com/WDXwang/maccms-source-checker/main/output/checked_sources.json",
    "https://raw.githubusercontent.com/meishero/moontvtransfercms/main/cms.json",
    "https://raw.githubusercontent.com/PacoZhou1/libretv-sources/main/libretv-sources.json",
    "https://raw.githubusercontent.com/zhouningkai/libretv-sources/main/libretv-sources.json",
]

# Sources that are predominantly adult / porn are never imported.
ADULT_NAME = re.compile(
    r"杏吧|老色|黄色仓库|番号|麻豆|探花|玉兔|小鸡|滴滴|大X子|辣椒|鲨鱼|新极品|精品X|乐播|155资源|"
    r"蕃茄|番茄|桃花|大地资源|lsb资源|hsck|fhapi|apilj|shayu|xingba|jipin|jingpinx|lbapi|dadiapi|"
    r"fqzy|thzy|apilsb|apiyutu|xiaojizy|ddapi|danaizi|成人|色情|情色|福利|里番|偷拍|自拍|"
    r"写真|丝袜|黑木耳|小黄人|森林资源|探探|av资源|AV资源|无码|有码|国产自拍|日韩无码|伦理",
    re.I,
)
ADULT_CLASS = re.compile(
    r"自拍|偷拍|盗摄|无码|有码|AV|麻豆|传媒|探花|约炮|嫖|强奸|迷奸|乱伦|SM|调教|主播|网红|黑料|网曝|"
    r"性爱|色情|情色|裸|人妻|熟女|少妇|巨乳|童颜|萝莉|人妖|女同|男同|双性|恋物|足交|口交|肛交|自慰|"
    r"高潮|淫|骚|三级|伦理|写真|福利|里番|成人|动漫精选|动漫专栏|卡通动漫|制服|丝袜|艳|群交|多P|"
    r"换脸|番号|GIGA|HEYZO|DMM|日韩|欧美精品|欧美劲爆|异族|重咸|重味|黑丝|白虎|嫩模|空姐|学生妹|"
    r"偷窥|露出|走光|无码流出|禁片|未删减|情欲|欲女|猛男|变态|厕所|兽交|幼女|未成年",
    re.I,
)


def clean_name(name: str) -> str:
    n = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", " ", name or "").strip()
    return re.sub(r"\s+", " ", n) or "未命名源"


def norm_url(url: str) -> str:
    u = (url or "").strip()
    u = re.sub(r"\?ac=list$", "", u)
    return u.rstrip("/")


def host_of(url: str) -> str:
    try:
        h = (urllib.parse.urlparse(url).hostname or "").lower()
        return h[4:] if h.startswith("www.") else h
    except Exception:
        return ""


def http_get(url: str, timeout: int = 12) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""
    except Exception:
        return 0, b""


def parse_json(data: bytes):
    try:
        return json.loads(data.decode("utf-8", "ignore").lstrip("\ufeff"))
    except Exception:
        return None


def extract_entries(doc):
    """Extract (name, url, is_adult) tuples from the known list formats."""
    entries = []
    if isinstance(doc, list):
        raw = doc
        kind = "plain"
    elif isinstance(doc, dict):
        if isinstance(doc.get("sources"), list):
            raw, kind = doc["sources"], "sources"
        elif isinstance(doc.get("results"), list):
            raw, kind = doc["results"], "results"
        elif isinstance(doc.get("sites"), list):
            raw, kind = [s for s in doc["sites"] if str(s.get("type")) == "1"], "sites"
        else:
            return []
    else:
        return []
    for e in raw:
        if not isinstance(e, dict):
            continue
        name = e.get("name") or e.get("api_name") or ""
        url = e.get("url") or e.get("api") or ""
        if not url or not re.match(r"^https?://", str(url).strip()):
            continue
        adult = bool(e.get("isAdult") or e.get("adult"))
        entries.append((str(name), str(url), adult))
    return entries


def fetch_candidates() -> tuple[dict[str, str], list[str], list[str]]:
    cands: dict[str, str] = {}
    errors: list[str] = []
    logs: list[str] = []
    for src in SOURCE_LISTS:
        code, body = http_get(src, timeout=25)
        if code != 200:
            errors.append(f"{src} -> HTTP {code}")
            continue
        doc = parse_json(body)
        if doc is None:
            errors.append(f"{src} -> not JSON")
            continue
        entries = extract_entries(doc)
        added = 0
        for name, url, adult in entries:
            u = norm_url(url)
            if not u or not re.match(r"^https?://", u):
                continue
            if adult or ADULT_NAME.search(name or ""):
                continue
            if u not in cands:
                cands[u] = name
                added += 1
        logs.append(f"{src.split('/')[3]}/{src.split('/')[4]} -> {len(entries)} entries, {added} new")
    return cands, errors, logs


def search_source(url: str) -> dict:
    """Test an Apple CMS API for relevance and a playable URL field."""
    out = {"ok": False, "relevance": 0, "results": 0, "sample": "", "m3u8": "", "m3u8_host": "", "play": "", "error": ""}
    try:
        for kw in ("庆余年", "流浪地球"):
            q = url + ("&" if "?" in url else "?") + "ac=videolist&wd=" + urllib.parse.quote(kw)
            code, body = http_get(q)
            doc = parse_json(body)
            if not isinstance(doc, dict):
                out["error"] = f"HTTP {code}, non-JSON"
                continue
            lst = doc.get("list") or []
            rel = sum(1 for x in lst if kw in str(x.get("vod_name") or ""))
            if lst and rel > 0:
                first = lst[0]
                play = str(first.get("vod_play_url") or "")
                if not play:
                    dq = url + ("&" if "?" in url else "?") + "ac=detail&ids=" + str(first.get("vod_id"))
                    c2, b2 = http_get(dq)
                    d2 = parse_json(b2)
                    dl = (d2 or {}).get("list") or []
                    if dl:
                        play = str(dl[0].get("vod_play_url") or "")
                m = re.search(r"https?://[^\s#$'\"<>]+?\.m3u8(?:\?[^\s'\"<>]*)?", play)
                out.update(
                    ok=True,
                    relevance=rel,
                    results=len(lst),
                    sample=str(first.get("vod_name") or "")[:24],
                    m3u8=m.group(0) if m else "",
                    m3u8_host=host_of(m.group(0)) if m else "",
                    play=play[:200],
                )
                return out
        out["ok"] = False
        if not out["error"]:
            out["error"] = "no relevant results"
        return out
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)[:80]
        return out


def check_play(url: str) -> str:
    if not url:
        return "no-m3u8"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": "bytes=0-2048"})
    try:
        with urllib.request.urlopen(req, timeout=10, context=SSL_CTX) as r:
            data = r.read(2048)
            return f"{r.status}/m3u8" if b"#EXTM3U" in data else f"{r.status}/other"
    except urllib.error.HTTPError as e:
        return f"{e.code}/http"
    except Exception:
        return "ERR"


def classes_adult_ratio(url: str) -> tuple[float, int, list[str]]:
    code, body = http_get(url + ("&" if "?" in url else "?") + "ac=list", timeout=8)
    doc = parse_json(body)
    cls: list[str] = []
    if isinstance(doc, dict):
        cls = [str(c.get("type_name") or c.get("name") or "") for c in (doc.get("class") or [])]
    # de-dupe while keeping order
    seen: list[str] = []
    for c in cls:
        if c and c not in seen:
            seen.append(c)
    hits = [c for c in seen if ADULT_CLASS.search(c)]
    return (len(hits) / len(seen) if seen else 0.0), len(seen), hits


def main() -> int:
    started = time.time()
    baseline = json.load(open(DATA, encoding="utf-8"))
    base_sources = baseline.get("sources") or []
    live_sources = baseline.get("liveSources") or []
    base_urls = {norm_url(s.get("url", "")) for s in base_sources}
    used_names = {str(s.get("name", "")) for s in base_sources}
    print(f"baseline: {len(base_sources)} VOD, {len(live_sources)} live", flush=True)

    cands, fetch_errors, logs = fetch_candidates()
    for line in logs:
        print("list:", line)
    for e in fetch_errors:
        print("list error:", e)
    new_candidates = {u: n for u, n in cands.items() if u not in base_urls}
    print(f"candidate APIs: {len(new_candidates)} new (+ baseline)", flush=True)

    # 1) test baseline and candidates for search relevance
    all_urls = [norm_url(s.get("url", "")) for s in base_sources] + list(new_candidates.keys())
    results: dict[str, dict] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
        futs = {ex.submit(search_source, u): u for u in all_urls}
        for f in concurrent.futures.as_completed(futs):
            u = futs[f]
            try:
                results[u] = f.result()
            except Exception as e:  # noqa: BLE001
                results[u] = {"ok": False, "error": str(e)[:80]}

    base_failed = [s for s in base_sources if not results.get(norm_url(s.get("url", "")), {}).get("ok")]
    for s in base_failed:
        r = results.get(norm_url(s.get("url", "")), {})
        print(f"baseline FAILED: {s.get('name')} {s.get('url')} -> {r.get('error')}")

    known_api_hosts = {host_of(norm_url(s.get("url", ""))) for s in base_sources}
    known_play_hosts = {
        results.get(norm_url(s.get("url", "")), {}).get("m3u8_host", "")
        for s in base_sources
        if results.get(norm_url(s.get("url", "")), {}).get("m3u8_host")
    }

    # 2) screen new candidates: only genuinely new API/play hosts, playable this run
    accepted_new: list[dict] = []
    rejected: list[dict] = []
    for u, name in new_candidates.items():
        r = results.get(u, {})
        if not r.get("ok"):
            rejected.append({"name": clean_name(name), "url": u, "reason": r.get("error") or "search failed"})
            continue
        if not r.get("m3u8"):
            rejected.append({"name": clean_name(name), "url": u, "reason": "no m3u8 play url"})
            continue
        api_host = host_of(u)
        if api_host in known_api_hosts:
            rejected.append({"name": clean_name(name), "url": u, "reason": "duplicate api host"})
            continue
        play_host = r.get("m3u8_host", "")
        if play_host and play_host in known_play_hosts:
            rejected.append({"name": clean_name(name), "url": u, "reason": "duplicate play host"})
            continue
        if not (play_status := check_play(r.get("m3u8", ""))).startswith("2") or not play_status.endswith("/m3u8"):
            rejected.append({"name": clean_name(name), "url": u, "reason": f"play check {play_status}"})
            continue
        ratio, total_cls, hits = classes_adult_ratio(u)
        if total_cls >= 4 and ratio >= 0.25:
            rejected.append({"name": clean_name(name), "url": u, "reason": f"adult classes {len(hits)}/{total_cls}"})
            continue
        known_api_hosts.add(api_host)
        if play_host:
            known_play_hosts.add(play_host)
        # keep the source name unique
        cn = clean_name(name)
        if cn in used_names:
            i = 2
            while f"{cn} {i}" in used_names:
                i += 1
            cn = f"{cn} {i}"
        used_names.add(cn)
        accepted_new.append(
            {
                "name": cn,
                "url": u,
                "isAdult": False,
                "_relevance": r.get("relevance", 0),
                "_sample": r.get("sample", ""),
                "_play": check_play(r.get("m3u8", "")),
            }
        )
    accepted_new.sort(key=lambda x: (-x["_relevance"], x["name"]))
    room = max(0, MAX_SOURCES - len(base_sources))
    if len(accepted_new) > room:
        deferred = accepted_new[room:]
        accepted_new = accepted_new[:room]
        for x in deferred:
            rejected.append({"name": x["name"], "url": x["url"], "reason": "weekly cap reached"})
    print(f"new accepted: {len(accepted_new)}; rejected: {len(rejected)}", flush=True)

    # 3) baseline play checks (diagnostic only)
    base_report = []
    for s in base_sources:
        u = norm_url(s.get("url", ""))
        r = results.get(u, {})
        base_report.append(
            {
                "name": s.get("name"),
                "url": u,
                "ok": bool(r.get("ok")),
                "relevance": r.get("relevance", 0),
                "sample": r.get("sample", ""),
                "m3u8": bool(r.get("m3u8")),
                "play": check_play(r.get("m3u8", "")),
            }
        )

    out_sources = []
    for s in base_sources:
        out_sources.append({"name": s.get("name"), "url": norm_url(s.get("url", "")), "isAdult": bool(s.get("isAdult", False))})
    for s in accepted_new:
        out_sources.append({"name": s["name"], "url": s["url"], "isAdult": False})

    out = {
        "name": baseline.get("name") or "LibreTV 周更源",
        "version": 2,
        "sources": out_sources,
        "liveSources": live_sources,
    }
    with open(DATA, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.write("\n")

    report = {
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "sources": len(out_sources),
        "liveSources": len(live_sources),
        "baseline": len(base_sources),
        "baselineFailed": len(base_failed),
        "newAccepted": len(accepted_new),
        "newAcceptedList": [
            {"name": x["name"], "url": x["url"], "sample": x["_sample"], "play": x["_play"]}
            for x in accepted_new
        ],
        "candidateLists": logs,
        "candidateListErrors": fetch_errors,
        "baselineChecks": base_report,
        "rejectedNew": rejected[:80],
        "rejectedNewCount": len(rejected),
        "elapsedSeconds": round(time.time() - started, 1),
    }
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write("\n")
    print(json.dumps({k: report[k] for k in ("sources", "liveSources", "baselineFailed", "newAccepted", "elapsedSeconds")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
