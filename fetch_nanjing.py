# -*- coding: utf-8 -*-
"""抓取南京本地新闻（最近 N 天）。

用法：
    python fetch_nanjing.py --days 7 --out data/news.json

数据源：
    1. 南京市政府网 · 南京要闻  https://www.nanjing.gov.cn/njxx/
    2. 龙虎网 · 南京要闻      http://gov.longhoo.net/
"""
import argparse
import json
import re
import ssl
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

_last_hit = [0.0]


def get(url, referer=None, tries=4, delay=2.0, timeout=30):
    """带重试与限速的 GET，返回 (status, text) 或 (None, err)。"""
    err = None
    for i in range(tries):
        wait = delay + _last_hit[0] + 1.0 - time.time()
        if wait > 0:
            time.sleep(wait)
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Referer": referer or "https://www.nanjing.gov.cn/",
                "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9",
            })
            with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
                raw = r.read()
                _last_hit[0] = time.time()
                return r.status, raw.decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"
            time.sleep(3 * (i + 1))
    return None, err


def clean(s):
    s = re.sub(r"<[^>]+>", "", s)
    s = s.replace("&nbsp;", " ").replace("&amp;", "&").replace("&quot;", '"')
    s = s.replace("&#39;", "'").replace("&lt;", "<").replace("&gt;", ">")
    return re.sub(r"[ \t\r\f\v]+", " ", s)


def extract_article(html):
    """抽取正文段落。"""
    m = re.search(r'<div[^>]+class="view TRS_UEDITOR[^"]*"[^>]*>(.*)', html, re.S)
    if not m:
        m = re.search(r'<div[^>]+(?:id|class)="(?:zoom|artibody|TRS_Editor)"[^>]*>(.*)', html, re.S)
    if not m:
        return ""
    block = m.group(1)
    # 截到脚注/翻页前
    block = re.split(r'(?:<div[^>]+class="(?:share|page|next|prev)|<!--\s*底部)', block)[0]
    paras = re.findall(r"<p[^>]*>(.*?)</p>", block, re.S)
    if len(paras) < 2:
        paras = [block]
    out = []
    for p in paras:
        t = clean(p).strip()
        if len(t) >= 8 and not t.startswith(("当前位置", "【字体", "打印")):
            out.append(t)
    return "\n".join(out)


def fetch_gov_njxx(days, max_pages=6, log=print):
    """南京市政府网 · 南京要闻，按日期分页（index.html, index_1.html, ...）。"""
    base = "https://www.nanjing.gov.cn/njxx/"
    cutoff = date.today() - timedelta(days=days)
    seen, items = set(), []
    for page in range(1, max_pages + 1):
        url = base if page == 1 else f"{base}index_{page - 1}.html"
        st, html = get(url)
        if st != 200:
            log(f"  [gov] 列表第{page}页失败: {html}")
            break
        rows = re.findall(r'<a[^>]+href="(\./20\d{4}/t(\d{8})_\d+\.html)"[^>]*>(.*?)</a>', html, re.S)
        if not rows:
            log(f"  [gov] 列表第{page}页无条目")
            break
        page_dates = []
        for href, d8, raw_title in rows:
            d = datetime.strptime(d8, "%Y%m%d").date()
            page_dates.append(d)
            if d < cutoff:
                continue
            link = "https://www.nanjing.gov.cn/njxx/" + href[2:]
            if link in seen:
                continue
            seen.add(link)
            title = clean(raw_title).strip()
            items.append({"source": "南京市政府网·南京要闻", "title": title,
                          "url": link, "date": d.isoformat()})
        log(f"  [gov] 第{page}页 {len(rows)} 条，日期 {min(page_dates)}~{max(page_dates)}")
        if max(page_dates) < cutoff:
            break
    return items


def fetch_longhoo(days, log=print):
    """龙虎网 · 南京要闻。列表每条含日期。"""
    cutoff = date.today() - timedelta(days=days)
    st, html = get("http://gov.longhoo.net/", referer="http://www.longhoo.net/")
    if st != 200:
        log(f"  [longhoo] 失败: {html}")
        return []
    items, seen = [], set()
    # 形如 <a href="//news.longhoo.net/2026/njxw_1128/888187.html" ...>标题</a>
    for m in re.finditer(
            r'<a[^>]+href="((?:https?:)?//news\.longhoo\.net/\d{4}/[\w]+_(\d{4})/\d+\.html)"[^>]*>(.*?)</a>',
            html, re.S):
        link, mmdd, raw_title = m.group(1), m.group(2), m.group(3)
        if link.startswith("//"):
            link = "http:" + link
        title = clean(raw_title).strip()
        if not title or len(title) < 6 or link in seen:
            continue
        try:
            d = date(date.today().year, int(mmdd[:2]), int(mmdd[2:]))
        except ValueError:
            continue
        if d < cutoff:
            continue
        seen.add(link)
        items.append({"source": "龙虎网·南京要闻", "title": title,
                      "url": link, "date": d.isoformat()})
    log(f"  [longhoo] {len(items)} 条")
    return items


def fetch_bendibao(days, log=print):
    """本地宝南京 · 资讯快递。URL 形如 /news/20261126/184381.shtm 内含日期。"""
    cutoff = date.today() - timedelta(days=days)
    st, html = get("https://nj.bendibao.com/news/", referer="https://nj.bendibao.com/")
    if st != 200:
        log(f"  [bendibao] 失败: {html}")
        return []
    items, seen = [], set()
    for m in re.finditer(r'<a[^>]+href="(https://nj\.bendibao\.com/news/(\d{5,8})/\d+\.shtm)"[^>]*>(.*?)</a>',
                         html, re.S):
        link, ds, raw_title = m.group(1), m.group(2), m.group(3)
        title = clean(raw_title).strip()
        if not title or link in seen:
            continue
        d = parse_compact_date(ds)
        if d is None or d < cutoff or d > date.today():
            continue
        seen.add(link)
        items.append({"source": "本地宝·南京", "title": title, "url": link, "date": d.isoformat()})
    log(f"  [bendibao] {len(items)} 条")
    return items


def parse_compact_date(ds):
    """20261126 / 2026721 -> date。"""
    if len(ds) not in (6, 7, 8):
        return None
    year = int(ds[:4])
    rest = ds[4:]
    for cut in (2, 1):
        if len(rest) <= cut:
            continue
        try:
            mo, dd = int(rest[:cut]), int(rest[cut:])
        except ValueError:
            continue
        if 1 <= mo <= 12 and 1 <= dd <= 31:
            try:
                return date(year, mo, dd)
            except ValueError:
                continue
    return None


def extract_bendibao(html):
    """本地宝 文章正文：div.article-content.content-box 里的 <p>。"""
    m = re.search(r'<div[^>]+class="article-content[^"]*"[^>]*>(.*)', html, re.S)
    if not m:
        return ""
    block = re.split(r'<div[^>]+class="(?:recommend-content|content-panel)', m.group(1))[0]
    paras = re.findall(r"<p[^>]*>(.*?)</p>", block, re.S)
    out = []
    for p in paras:
        t = clean(p).replace("\u3000", " ").strip()
        if len(t) >= 8:
            out.append(t)
    return "\n".join(out)


TITLE_SUFFIX = re.compile(
    r"\s*[-_|｜]\s*(?:南京本地宝|南京市人民政府|南京发布|澎湃新闻|南京要闻|政务公开).*$")
TITLE_INNER = re.compile(r"_(?:南京要闻|政务公开|新闻发布|部门动态|中共南京市委).*$")


def page_title(html):
    m = re.search(r"<title>(.*?)</title>", html, re.S)
    if not m:
        return ""
    t = clean(m.group(1)).strip()
    t = TITLE_SUFFIX.sub("", t)
    t = TITLE_INNER.sub("", t)
    return t.strip()


def enrich(items, log=print, keep_text=True):
    for i, it in enumerate(items, 1):
        st, html = get(it["url"])
        if st != 200 and "bendibao.com" in it["url"]:
            time.sleep(3)  # 本地宝偶发 403，换个 Referer 再试一次
            st, html = get(it["url"], referer="https://nj.bendibao.com/news/", tries=2, delay=1.5)
        if st != 200:
            log(f"  [{i}/{len(items)}] 正文失败 {it['title'][:20]}: {html}")
            it.setdefault("text", "")
            continue
        if "bendibao.com" in it["url"]:
            text = extract_bendibao(html)
        else:
            text = extract_article(html)
        it["text"] = text[:3000] if keep_text else ""
        full = page_title(html)
        if full and len(full) > len(it["title"]):
            it["title"] = full
        log(f"  [{i}/{len(items)}] {it['date']} {it['title'][:24]} ({len(it['text'])}字)")
    return items


def enrich_into(items, n, log=print, keep_text=True):
    """只抓前 n 条正文，其余条目原样保留（不丢列表）。"""
    enrich(items[:n], log=log, keep_text=keep_text)
    for it in items[n:]:
        it.setdefault("text", "")
    return items


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--out", default="data/news.json")
    ap.add_argument("--no-text", action="store_true")
    ap.add_argument("--only", default="", help="gov | longhoo")
    args = ap.parse_args()

    log = lambda m: print(m, flush=True)
    log(f"抓取最近 {args.days} 天（截止 {date.today()}）")
    items = []
    if args.only in ("", "gov"):
        items += fetch_gov_njxx(args.days, log=log)
    if args.only in ("", "longhoo"):
        items += fetch_longhoo(args.days, log=log)
    if args.only in ("", "bendibao"):
        items += fetch_bendibao(args.days, log=log)

    # 去重（标题相同视为同一事件）
    uniq, titles = [], set()
    for it in sorted(items, key=lambda x: (x["date"], x["source"]), reverse=True):
        key = re.sub(r"[^\w\u4e00-\u9fa5]", "", it["title"])[:20]
        if key in titles:
            continue
        titles.add(key)
        uniq.append(it)

    log(f"去重后 {len(uniq)} 条，开始抓正文…")
    uniq = enrich(uniq, log=log, keep_text=not args.no_text)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {"generated_at": datetime.now().isoformat(timespec="seconds"),
               "days": args.days, "count": len(uniq), "items": uniq}
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"已写入 {out}（{len(uniq)} 条）")


if __name__ == "__main__":
    sys.exit(main())
