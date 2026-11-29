# -*- coding: utf-8 -*-
"""抓取「南京发布」澎湃号全部文章（最近 N 天）。

澎湃号 6899312 = 南京发布（南京市委宣传部官方发布号）。
列表：POST https://api.thepaper.cn/contentapi/cont/pph/gov
      body {"pageSize":10,"pageNum":1,"contType":0,"excludeContIds":[],"pphId":6899312,"startTime":<游标>}
      startTime 传上一页最后一条的 pubTimeLong（0 表示最新）。
详情：GET  https://api.thepaper.cn/contentapi/article/detail/{contId}

用法：
    python fetch_thepaper.py --days 7 --out data/thepaper.json
"""
import argparse
import json
import re
import ssl
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

PPH_ID = 6899312
LIST_API = "https://api.thepaper.cn/contentapi/cont/pph/gov"
DETAIL_API = "https://api.thepaper.cn/contentapi/article/detail/{}"
ARTICLE_URL = "https://www.thepaper.cn/newsDetail_forward_{}"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")
TZ = timezone(timedelta(hours=8))
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE


def _req(url, data=None, ref="https://www.thepaper.cn/gov_6899312"):
    headers = {"User-Agent": UA, "Referer": ref, "Accept": "application/json, */*"}
    if data is not None:
        headers["Content-Type"] = "application/json"
        headers["Origin"] = "https://www.thepaper.cn"
        data = json.dumps(data).encode()
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(req, timeout=30, context=CTX) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def html_to_text(html):
    if not html:
        return ""
    html = re.sub(r"<script.*?</script>|<style.*?</style>", "", html, flags=re.S)
    blocks = re.split(r"</p>|<br\s*/?>|</div>", html)
    out = []
    for b in blocks:
        t = re.sub(r"<[^>]+>", "", b)
        t = (t.replace("&nbsp;", " ").replace("&amp;", "&").replace("&quot;", '"')
             .replace("&lt;", "<").replace("&gt;", ">").replace("&#39;", "'"))
        t = re.sub(r"[ \t\r\f\v]+", " ", t).strip()
        if len(t) >= 6:
            out.append(t)
    return "\n".join(out)


def fetch_list(days, page_size=10, max_pages=30, log=print):
    cutoff = datetime.now(TZ) - timedelta(days=days)
    cursor, seen, items = 0, set(), []
    for page in range(1, max_pages + 1):
        js = _req(LIST_API, {"pageSize": page_size, "pageNum": 1, "contType": 0,
                             "excludeContIds": [], "pphId": PPH_ID, "startTime": cursor})
        lst = (js.get("data") or {}).get("list") or []
        if not lst:
            break
        added = 0
        for x in lst:
            cid = x.get("contId")
            if not cid or cid in seen:
                continue
            seen.add(cid)
            ms = x.get("pubTimeLong") or 0
            dt = datetime.fromtimestamp(ms / 1000, TZ)
            if dt < cutoff:
                continue
            items.append({"source": "南京发布·澎湃号", "title": (x.get("name") or "").strip(),
                          "url": ARTICLE_URL.format(cid), "cont_id": cid,
                          "date": dt.date().isoformat(),
                          "datetime": dt.isoformat(timespec="minutes"),
                          "pub_time_long": ms})
            added += 1
        oldest = min((x.get("pubTimeLong") or 0) for x in lst)
        log(f"  [thepaper] 第{page}页 {len(lst)} 条，新增 {added}，最早 "
            f"{datetime.fromtimestamp(oldest / 1000, TZ).strftime('%m-%d %H:%M')}")
        if added == 0 or oldest < cutoff.timestamp() * 1000:
            break
        if oldest == cursor:
            break
        cursor = oldest
        time.sleep(1.0)
    return items


def fetch_texts(items, log=print):
    for i, it in enumerate(items, 1):
        try:
            js = _req(DETAIL_API.format(it["cont_id"]), ref=it["url"])
            cd = (js.get("data") or {}).get("contentDetail") or {}
            it["text"] = html_to_text(cd.get("content") or "")[:4000]
            it["author"] = cd.get("author") or ""
            it["summary"] = (cd.get("summary") or "").strip()
            full = (cd.get("name") or "").strip()
            if full and len(full) > len(it["title"]):
                it["title"] = full
            log(f"  [{i}/{len(items)}] {it['date']} {len(it['text'])}字 "
                f"{(it['title'] or '')[:22]}")
        except Exception as e:  # noqa: BLE001
            it["text"] = ""
            log(f"  [{i}/{len(items)}] 详情失败 {it['cont_id']}: {type(e).__name__}: {e}")
        time.sleep(0.6)
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--out", default="data/thepaper.json")
    ap.add_argument("--no-text", action="store_true")
    args = ap.parse_args()
    log = lambda m: print(m, flush=True)

    log(f"抓取「南京发布」澎湃号最近 {args.days} 天")
    items = fetch_list(args.days, log=log)
    log(f"列表共 {len(items)} 条，抓正文…")
    if not args.no_text:
        items = fetch_texts(items, log=log)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"generated_at": datetime.now().isoformat(timespec="seconds"),
               "source": "南京发布·澎湃号(pphId=6899312)", "days": args.days,
               "count": len(items), "items": items}
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"已写入 {out}（{len(items)} 条）")


if __name__ == "__main__":
    sys.exit(main())
