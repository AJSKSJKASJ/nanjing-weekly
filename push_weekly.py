# -*- coding: utf-8 -*-
"""南京周报 · 推送到微信（PushPlus）。

与「外刊摘录」日报完全分开：
  · 独立目录、独立脚本、独立计划任务（NanjingWeekly）
  · 独立 token 变量 NJ_PUSHPLUS_TOKEN（找不到才退回 PUSHPLUS_TOKEN）
  · 消息标题固定带「南京周报」，正文配色也是这边的蓝绿，一眼能分出两条推送

用法：
    python push_weekly.py --dry-run         # 只生成预览预览稿，不发
    python push_weekly.py --test            # 发一条 60 字的测试消息
    python push_weekly.py                   # 抓取 → 生成页面 → 推送
    python push_weekly.py --no-build        # 用今天已有的 data/weekly_*.json 直接推
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import build_weekly as bw  # noqa: E402

ROOT = Path(__file__).parent
CFG = ROOT / "config.json"
PREVIEW = ROOT / "_preview"
PUSH_URL = "https://www.pushplus.plus/send"

ACCENT = "#3f7188"
GREEN = "#6f9c82"
SUB = "#647780"
INK = "#22343c"


def cfg():
    data = {}
    if CFG.exists():
        try:
            data = json.loads(CFG.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] config.json 读不动：{exc}")
    token = os.environ.get("NJ_PUSHPLUS_TOKEN") or data.get("pushplus_token") or ""
    if not token:
        token = os.environ.get("PUSHPLUS_TOKEN", "")
        if token:
            print("[info] 用的是 PUSHPLUS_TOKEN（和外刊共用同一个 token，靠标题区分）")
    base = os.environ.get("NJ_PAGE_BASE_URL") or data.get("page_base_url") or ""
    return token.strip(), base.strip().rstrip("/")


def send(token, title, html):
    body = json.dumps({"token": token, "title": title, "content": html,
                       "template": "html"}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(PUSH_URL, data=body, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        print(f"[warn] PushPlus HTTP {exc.code}: {exc.read()[:200]!r}", file=sys.stderr)
        return False
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] PushPlus 异常：{exc}", file=sys.stderr)
        return False
    try:
        data = json.loads(raw)
    except Exception:  # noqa: BLE001
        print(f"[warn] 返回不是 JSON：{raw[:200]}")
        return False
    ok = data.get("code") == 200
    print(f"[info] PushPlus {'成功' if ok else '失败：' + raw[:200]}")
    return ok


def esc(s):
    return (str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def short(s, n):
    s = (s or "").strip()
    return s if len(s) <= n else s[:n].rstrip("，、；：") + "…"


def build_html(p):
    d0, d1 = p["range"]
    m0, m1 = d0[5:].replace("-", "/"), d1[5:].replace("-", "/")
    st = p["stats"]
    rows = []
    for i, h in enumerate(p["highlights"][:5], 1):
        rows.append(
            f"<div style='margin:14px 0 0;padding-left:22px;position:relative'>"
            f"<span style='position:absolute;left:0;top:-2px;font:700 15px/1.2 Georgia,serif;"
            f"color:{GREEN}'>{i:02d}</span>"
            f"<div style='font-size:15px;font-weight:600;line-height:1.45'>{esc(h['title'])}</div>"
            f"<div style='font-size:13px;color:{SUB};line-height:1.6;margin-top:3px'>"
            f"{esc(short(h['gist'], 62))}</div></div>")

    watch = "".join(
        f"<div style='margin:8px 0 0'><span style='display:inline-block;min-width:52px;"
        f"font:600 12px/1.6 Georgia,serif;color:{ACCENT}'>{esc(w['when'])}</span>"
        f"<span style='font-size:13.5px;color:{INK}'>{esc(short(w['title'], 22))}</span>"
        f"<span style='font-size:12px;color:{SUB}'> · {esc(w['when_sub'])}</span></div>"
        for w in p["watch"])

    link = ""
    token, base = cfg()
    if base:
        stamp = datetime.now().strftime("%Y%m%d%H%M")
        link = (f"<p style='margin:18px 0 0'><a href='{base}/?d={stamp}' "
                f"style='color:{ACCENT}'>打开完整版页面 →</a></p>")

    m = re.search(r"这类有 (\d+) 条", p["ignore"])
    skip = (f"会议、签约、榜单、领导活动、全国性科普这类共 {m.group(1)} 条，可以划过。"
            if m else "会议、签约、榜单、领导活动这类都可以划过。")

    return (
        f"<div style='font-size:15px;line-height:1.7;color:{INK}'>"
        f"<p style='margin:0 0 2px;font-size:11.5px;letter-spacing:.14em;color:{SUB}'>"
        f"NANJING WEEKLY · {m0}–{m1}</p>"
        f"<p style='margin:0 0 4px;font-size:13px;color:{SUB}'>三源合并抓了 {st['raw']} 条，"
        f"拆成 {st['facts']} 条事实，去重后 {st['deduped']} 条，挑出 {st['shown']} 条</p>"
        f"<p style='margin:16px 0 2px;font-size:11px;letter-spacing:.2em;color:{ACCENT}'>本周要闻</p>"
        + "".join(rows)
        + (f"<p style='margin:20px 0 2px;font-size:11px;letter-spacing:.2em;color:{ACCENT}'>值得留意</p>{watch}"
           if watch else "")
        + f"<p style='margin:18px 0 0;font-size:12px;color:{SUB};line-height:1.7'>{esc(skip)}</p>"
        + link
        + "</div>")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--no-build", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--test", action="store_true")
    args = ap.parse_args()

    token, _ = cfg()

    if args.test:
        if not token:
            print("[fail] 没有 token：先填 config.json 的 pushplus_token，或设 NJ_PUSHPLUS_TOKEN")
            return 1
        ok = send(token, "🧪 南京周报 · 测试消息",
                  "<p style='font-size:15px'>这条来自「南京周报」，不是外刊摘录。"
                  "收到就说明通道没问题，下周一开始正常推。</p>")
        return 0 if ok else 1

    if args.no_build:
        cache = bw.DATA / f"weekly_{date.today():%Y%m%d}.json"
        if not cache.exists():
            print(f"[fail] 没有今天的缓存：{cache}")
            return 1
        payload = json.loads(cache.read_text(encoding="utf-8"))
    else:
        payload = bw.build(args.days)

    html = build_html(payload)
    d0, d1 = payload["range"]
    title = f"📰 南京周报 · {d0[5:].replace('-', '/')}–{d1[5:].replace('-', '/')}"

    PREVIEW.mkdir(exist_ok=True)
    (PREVIEW / "push_preview.html").write_text(
        f"<!doctype html><meta charset='utf-8'><title>{esc(title)}</title>"
        f"<body style='background:#eef3f4;margin:0;padding:18px'>"
        f"<div style='max-width:420px;margin:0 auto;background:#fff;border-radius:6px;"
        f"padding:18px 20px'><p style='margin:0 0 10px;font-size:13px;color:#94a3a8'>"
        f"【微信里长这样】</p>{html}</div></body>",
        encoding="utf-8")
    print(f"[info] 预览稿 {PREVIEW / 'push_preview.html'}")
    print(f"[info] 标题：{title}（正文 {len(html)} 字符）")

    if args.dry_run:
        print("[info] --dry-run：没有发送")
        return 0
    if not token:
        print("[fail] 没有 token：填 config.json 或设 NJ_PUSHPLUS_TOKEN / PUSHPLUS_TOKEN")
        return 1
    ok = send(token, title, html)
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"[error] {exc}", file=sys.stderr)
        token, _ = cfg()
        if token:
            send(token, "⚠️ 南京周报失败",
                 f"<p style='font-size:14px'>这周没生成内容：{esc(str(exc)[:180])}</p>"
                 "<p style='font-size:13px;color:#647780'>可以先看看是不是网络或源头挂了。</p>")
        raise
