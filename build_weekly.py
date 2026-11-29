# -*- coding: utf-8 -*-
"""南京周报 · 三层源合并 → 拆条 → 去重 → 排序 → 渲染网页。

三层源：
  ① 南京发布·澎湃号   （每日综合推文，民生最全，可拆成单条事实）
  ② 南京市政府网·南京要闻（政策/通告正本）
  ③ 本地宝·南京       （办事/预约/涨价这类提醒）

用法：
    python build_weekly.py --days 7        # 抓 + 合并 + 渲染
    python build_weekly.py --render-cache  # 只重渲染（读 data/weekly_*.json）
"""
import argparse
import html as htmllib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import fetch_nanjing as fn  # noqa: E402
import fetch_thepaper as ft  # noqa: E402

DATA = Path(__file__).parent / "data"
DOCS = Path(__file__).parent / "docs"

SOURCE_NAME = {"thepaper": "南京发布", "gov": "市政府网", "bendibao": "本地宝"}
SOURCE_SHORT = {"thepaper": "发布", "gov": "政务", "bendibao": "本地宝"}
SOURCE_WEIGHT = {"thepaper": 3.2, "gov": 2.0, "bendibao": 3.4}

# ---- 影响日常生活的关键词
IMPACT = {
    "寒潮": 9, "降温": 7, "暴雨": 9, "台风": 9, "高温": 8, "霜冻": 8, "大风": 5,
    "雨雪": 8, "大雾": 5, "气温": 5, "入冬": 6, "冷空气": 6,
    "公交": 9, "地铁": 9, "线路调整": 10, "施工": 8, "封闭": 8, "限行": 9, "管制": 9,
    "交通": 5, "出行": 5, "停车": 5, "高铁": 6, "铁路": 6, "机场": 6, "掉头": 8,
    "油价": 9, "电价": 7, "燃气": 7, "补贴": 8, "社保": 7, "医保": 7, "公积金": 7,
    "预约": 7, "免费": 6, "门票": 6, "购票": 5, "消费券": 8, "摇号": 6, "中签": 6,
    "开学": 8, "考试": 8, "招生": 7, "放假": 8, "寒假": 9, "暑期": 6, "初选": 7,
    "医院": 5, "门诊": 6, "疫苗": 6, "流感": 7, "结婚登记": 6, "婚姻登记": 6,
    "停电": 8, "停水": 8, "水务": 6, "安检": 5,
    "施行": 6, "实施": 4, "启用": 5, "开通": 5, "调整": 4, "恢复": 3, "公示": 4,
    "马拉松": 6, "开业": 4, "演唱会": 4, "戏剧节": 3, "市集": 3, "咖啡": 2,
}
# ---- 政务噪声 / 软新闻噪声
NOISE = {
    "党代会": 10, "全会": 9, "常委会": 7, "审议": 7, "会见": 14, "座谈": 6,
    "调研": 6, "签约": 5, "落户": 4, "揭牌": 4, "荣获": 7, "获评": 6, "榜单": 5,
    "入选": 5, "表彰": 5, "代表团": 7, "书记": 5, "市长": 4, "干部": 5, "党建": 7,
    "开工仪式": 5, "招商": 4, "推介会": 4, "论坛": 3, "通讯社": 5, "刊发": 5,
    "董事长": 6, "央企": 4, "枢纽": 4, "班列": 5, "进出口": 4, "同比增长": 4,
    "合作平台": 3, "研究院": 2,
}
# 同一天、同一话题的多源报道 → 合并（只列容易撞车的民生话题）
MERGE_TOPICS = [
    ("油价", ["油价", "成品油", "汽油", "柴油"]),
    ("婚登", ["婚姻登记", "结婚登记"]),
    ("公交", ["公交", "线路调整"]),
    ("补贴", ["补贴", "摇号"]),
    ("纪念币", ["纪念币", "贵金属币", "丁未羊"]),
    ("咖啡季", ["咖啡季", "金陵π", "金陵π咖啡"]),
    ("南马", ["南京马拉松", "南马"]),
]
SOFT = {
    "热搜": 8, "网友": 5, "致癌": 8, "养生": 6, "减肥": 8, "干发帽": 10, "脱发": 8,
    "血糖": 8, "糖尿病": 8, "夫妻": 7, "男子": 6, "女子": 6, "太离谱": 6, "医生提醒": 5,
    "提醒：": 1, "别买": 4, "实测": 3, "纪念币": 5, "抽签": 4, "研究结果": 6,
    "教授": 3, "论文": 6, "期刊": 6, "学术": 5, "国际首次": 4,
    "00后": 6, "创业": 5, "合伙": 6, "神舟": 6, "航天": 5, "征集": 5, "入围": 5,
    "短视频": 5, "博览会": 2, "候鸟": 7, "天鹅": 7, "野生动物": 6,
    "补链强链": 8, "货运枢纽": 6, "定档": 3,
}
LOCAL = ["南京", "江苏", "金陵", "我市", "本市", "宁", "河西", "新街口", "江北新区",
         "玄武", "秦淮", "鼓楼", "建邺", "雨花台", "栖霞", "江宁", "浦口", "六合",
         "溧水", "高淳", "紫金山", "长江", "禄口", "仙林", "汤山"]

CATEGORIES = [
    ("天气与预警", "🌡", ["寒潮", "气温", "降温", "天气", "霜冻", "雨", "雪", "风", "雾",
                    "入冬", "回暖", "预警", "预报", "冷空气"]),
    ("交通出行", "🚇", ["公交", "地铁", "线路", "施工", "封闭", "限行", "管制", "出行",
                   "掉头", "车道", "停车", "高铁", "机场", "轮渡", "通车", "交通"]),
    ("政策与办事", "📋", ["实施", "施行", "通知", "办法", "规定", "补贴", "社保", "医保",
                    "公积金", "登记", "证件", "办理", "申请", "资格", "摇号", "预约", "新规"]),
    ("消费与活动", "🛒", ["油价", "电价", "消费", "券", "开业", "商场", "咖啡", "市集",
                    "演出", "戏剧", "博览会", "展销", "节", "免费", "票价"]),
    ("教育校园", "🎓", ["学校", "学生", "招生", "考试", "高校", "初选", "开学", "放假",
                   "寒假", "研学", "志愿", "大学", "中学"]),
    ("城市发展", "🏗", ["完工", "封顶", "开工", "通车", "地标", "医院", "院区", "建成",
                   "轨交", "研究院", "实验室", "综合体"]),
]
DEFAULT_CAT = ("其他", "📌")

# ---------------------------------------------------------------- HTML 样式

CSS = """
:root{--ink:#22343c;--sub:#6f848d;--line:#d8e5e7;--paper:#f6f9fa;--card:#fdfefe;
--accent:#3f7188;--gold:#6f9c82;--wash:#e7f1ee}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--paper);color:var(--ink);
font-family:"Noto Serif SC","Source Han Serif SC","Songti SC",Georgia,serif;
line-height:1.78;font-size:16px;-webkit-font-smoothing:antialiased}
.wrap{max-width:720px;margin:0 auto;padding:0 24px 90px}
a{color:inherit}
.mast{padding:38px 0 16px;text-align:center;border-bottom:1px solid var(--line);
position:relative}
.mast::after{content:"";position:absolute;left:50%;bottom:-1px;transform:translateX(-50%);
width:120px;height:2px;background:linear-gradient(90deg,var(--accent),var(--gold))}
.mast .en{font-family:Georgia,serif;font-size:10.5px;letter-spacing:.42em;color:var(--sub);
text-transform:uppercase}
.mast h1{font-size:clamp(34px,9vw,44px);letter-spacing:.16em;margin:8px 0 8px;font-weight:800;
text-indent:.16em}
.mast .meta{font-size:12.5px;color:var(--sub);letter-spacing:.08em}
.mast .meta b{color:var(--accent);font-weight:600}
.stats{display:flex;border-bottom:1px solid var(--line)}
.stats div{flex:1;text-align:center;padding:15px 2px 13px;border-right:1px solid var(--line)}
.stats div:last-child{border-right:0}
.stats b{display:block;font-size:22px;font-family:Georgia,serif;color:var(--accent);line-height:1.2}
.stats span{font-size:10.5px;color:var(--sub);letter-spacing:.12em}
.sec{margin:46px 0 0}
.sec .kicker{font-size:11px;letter-spacing:.3em;color:var(--gold);text-transform:uppercase;
font-family:Georgia,serif}
.sec h2{margin:2px 0 0;font-size:22px;letter-spacing:.08em;font-weight:800;display:flex;
align-items:baseline;gap:10px}
.sec h2 small{font-size:11.5px;color:var(--sub);letter-spacing:.06em;font-weight:400}
.rule{height:1px;background:var(--line);margin:10px 0 24px;position:relative}
.rule::after{content:"";position:absolute;left:0;top:-2px;width:42px;height:3px;
background:linear-gradient(90deg,var(--accent),var(--gold))}
.lead{font-size:15.5px;line-height:1.85;text-align:justify;margin:0 0 22px;color:#2b3b43}
.lead em{font-style:normal;background:linear-gradient(transparent 60%,var(--wash) 60%);padding:0 2px}
.top{display:flex;gap:16px;padding:20px 0 18px;border-top:1px solid var(--line)}
.top:first-of-type{border-top:2px solid var(--ink)}
.top .no{font-family:Georgia,serif;font-size:30px;line-height:.9;color:var(--gold);
min-width:36px;padding-top:4px;font-weight:700}
.top h3{margin:0 0 7px;font-size:18.5px;line-height:1.45;letter-spacing:.01em}
.top h3 a{text-decoration:none}
.top h3 a:hover{color:var(--accent)}
.top p{margin:0;font-size:14px;color:#3c4b53;line-height:1.72;text-align:justify}
.chips{margin-top:9px;font-size:11px;color:var(--sub)}
.chip{display:inline-block;border:1px solid var(--line);border-radius:2px;padding:1px 8px;
margin-right:6px;background:var(--card);letter-spacing:.04em}
.d-高{border-color:var(--accent);color:var(--accent);font-weight:600}
.d-中{border-color:var(--gold);color:#4f7a64}
.d-低{color:#8a979d}
.cat{margin-top:36px;background:var(--card);border:1px solid var(--line);padding:20px 22px 8px}
.cat h3{font-size:15.5px;margin:0 0 4px;letter-spacing:.08em;display:flex;
justify-content:space-between;align-items:baseline;border-bottom:1px solid var(--line);
padding-bottom:11px}
.cat h3 span.n{font-family:Georgia,serif;font-size:12px;color:var(--sub);letter-spacing:0}
.item{padding:13px 0;border-bottom:1px dotted var(--line)}
.item:last-child{border-bottom:0}
.item .t{font-size:15px;line-height:1.55;font-weight:600}
.item .t a{text-decoration:none}
.item .t a:hover{color:var(--accent)}
.item .s{font-size:13px;color:#46555d;margin-top:4px;line-height:1.65}
.item .m{margin-top:6px;font-size:11px;color:var(--sub)}
.watch{display:grid;grid-template-columns:64px 1fr;gap:14px;background:var(--card);
border:1px solid var(--line);border-left:4px solid var(--accent);padding:15px 18px;margin:0 0 12px}
.watch .d8{font-family:Georgia,serif;color:var(--accent);font-size:15px;line-height:1.25;
text-align:center;letter-spacing:.02em}
.watch .d8 small{display:block;font-size:10px;color:var(--sub);font-family:inherit;
letter-spacing:.1em}
.watch .wt{font-size:15px;font-weight:600;margin-bottom:4px}
.watch .wd{font-size:12.8px;color:#46555d;line-height:1.65}
.ignore{background:#eaf2ef;border-left:3px solid var(--gold);padding:16px 20px;font-size:12.8px;
color:#41525a;line-height:1.8}
.ignore b{color:var(--ink)}
.foot{margin-top:56px;border-top:1px solid var(--line);padding-top:18px;font-size:11.5px;
color:var(--sub);line-height:1.95;text-align:center;letter-spacing:.04em}
details{margin-top:16px;text-align:left;font-size:11px;color:#8a979d;line-height:1.85}
summary{cursor:pointer;letter-spacing:.1em;color:var(--sub)}
@media (max-width:520px){
 .wrap{padding:0 18px 70px}
 .top{gap:11px}.top .no{font-size:25px;min-width:29px}
 .watch{grid-template-columns:52px 1fr;gap:10px;padding:13px 14px}
 .cat{padding:16px 15px 6px}
}
@media print{body{background:#fff;font-size:10.5pt}.wrap{max-width:none;padding:0}
.top,.item,.watch,.cat{break-inside:avoid}details{display:none}}
"""

# ---------------------------------------------------------------- 文本工具

PUNCT = re.compile(r"[\s\u3000·：:，,。.！!？?、；;“”\"'‘’（）()\[\]【】《》<>—\-|/\\~～]+")
BOILER = re.compile(r"^(内容来源|编辑|校对|原标题|来源|记者|责编|审核|监制|图片来源|视频|"
                    r"点击查看大图|总要来趟南京|看看南京到底有多来斯|重点关注>>|详情)")


def norm(s):
    return PUNCT.sub("", (s or "").lower())


def grams(s):
    s = norm(s)
    return {s[i:i + 2] for i in range(len(s) - 1)} or ({s} if s else set())


def jac(a, b):
    A, B = grams(a), grams(b)
    if not A or not B:
        return 0.0
    return len(A & B) / len(A | B)


def html_strip(s):
    s = re.sub(r"<[^>]+>", "", s or "")
    for a, b in (("&nbsp;", " "), ("&amp;", "&"), ("&quot;", '"'), ("&#39;", "'")):
        s = s.replace(a, b)
    return s


def tidy(text):
    out = []
    for line in (text or "").split("\n"):
        t = line.strip()
        if not t or BOILER.match(t) or len(t) < 4:
            continue
        out.append(t)
    return "\n".join(out)


def flow(text):
    """把换行拼成可读的一句话流。"""
    t = tidy(text)
    # 行末正好是虚词/介词（的、了、在…）时直接接上，别硬塞逗号；
    # 注意别把「上下」「以下」这类词尾当成虚词，否则会吃掉逗号。
    t = re.sub(r"([的了和与及在为对把将向并或])\n", r"\1", t)
    t = t.replace("\n", "，")
    t = re.sub(r"([。！？；，、：])\，", r"\1", t)
    t = re.sub(r"，([。！？；：])", r"\1", t)
    t = re.sub(r"，{2,}", "，", t)
    return t.strip("，")


def one_line(text, limit=78):
    """挑一句最能说明问题的话：带关键词、够长、不太长。"""
    t = re.sub(r"^.*?【[^】]{3,40}】", "", flow(text), flags=re.S)
    t = re.sub(r"^(近日|日前|昨天|今天|昨日|据悉|据了解)[，,]?", "", t)
    junk = re.compile(r"对话框|关注.{0,8}后|公众号|回复【|扫码|点击(?:上方|下方|这里)|"
                      r"获取.{0,14}(入口|名单|日历)|手机访问|本地宝首页|ICP备")
    q_raw = [p.strip() for p in re.split(r"(?<=[。！？!?])", t) if len(p.strip()) >= 12]
    parts = [p for p in q_raw if not junk.search(p)]
    if not parts:
        # 整段都是引流/模板话术 → 交给调用方退回标题；本来就没有成句的，退回截断
        return "" if q_raw else (t[:limit] + ("…" if len(t) > limit else "")).strip()
    def weight(p):
        hits = sum(1 for k in IMPACT if k in p)
        return hits * 3 + min(len(p), 84) / 50
    best = max(parts[:6], key=weight)
    best = best.strip("，, ")
    return best[:limit] + ("…" if len(best) > limit else "")


ACTION_PATTERNS = [
    (re.compile(r"(?:截止|截至)\s*(\d{1,2})月(\d{1,2})日"), "截止"),
    (re.compile(r"(?:至|到)\s*(\d{1,2})月(\d{1,2})日\s*(?:止|24时|零时|截止)"), "截止"),
    (re.compile(r"(?:自|从)\s*(\d{1,2})月(\d{1,2})日\s*(?:24时|零时|起)"), "起"),
    (re.compile(r"(\d{1,2})月(\d{1,2})日\s*[—\-~至到]\s*(\d{1,2})日"), "期间"),
    (re.compile(r"(\d{1,2})月(\d{1,2})日"), "留意"),
]


def clean_title(t):
    t = re.sub(r"\s+", " ", (t or "")).strip(" ；，、。：:")
    t = re.sub(r"[（(]$", "", t)
    t = re.sub(r"_(南京要闻|政务公开|新闻发布|部门动态).*$", "", t)
    t = re.sub(r"_中共南京市委.*$", "", t)
    if len(t) > 30:
        cut = max(t.rfind(ch, 0, 30) for ch in "，。；！？、：")
        if cut >= 12:
            t = t[:cut].rstrip("，、：；") + "…"
        else:
            t = t[:30] + "…"
    return t


ACTION_WORDS = ("截止", "截至", "起执行", "起施行", "起实施", "起", "开始", "启动", "开放",
                "预约", "报名", "施行", "实施", "举行", "举办", "开跑", "开赛", "发放")


def watch_hint(blob, today):
    """找「下一个会用到的日子」，只认截止/起用/举办这类动作附近的日子。"""
    b = re.sub(r"\d{4}年", "", blob or "")
    for pat, label in ACTION_PATTERNS:
        for m in pat.finditer(b):
            mo, dd = int(m.group(1)), int(m.group(2))
            if not (1 <= mo <= 12 and 1 <= dd <= 31) or (mo, dd) < (today.month, today.day):
                continue
            ctx = b[max(0, m.start() - 26):m.end() + 22]
            if not any(w in ctx for w in ACTION_WORDS):
                continue
            return f"{mo}/{dd}", label
    return None, None


# ---------------------------------------------------------------- 拆条

TOC_LINE = re.compile(r"^[●•·]\s*(.+)$")


def split_item(it):
    """把一条抓取结果拆成若干「单条事实」。综合推文按目录标题对上正文段落。"""
    text = tidy(it.get("text") or it.get("summary") or "")
    title = (it.get("title") or "").strip()
    if not text:
        return [{"title": title, "body": "", "it": it}]

    lines = text.split("\n")
    toc = []
    body_start = 0
    for i, ln in enumerate(lines):
        m = TOC_LINE.match(ln)
        if m and len(m.group(1)) >= 4 and len(toc) < 12:
            toc.append(m.group(1).strip())
            body_start = i + 1
        elif toc and ln.strip():
            break
    rest = "\n".join(lines[body_start:]).strip()

    if len(toc) >= 3 and len(rest) > 200:
        rest = re.sub(r"^重点关注>>\s*", "", rest).strip()
        chunks = [c.strip() for c in re.split(r"详情\s*$|\n详情\n|\n详情$", rest, flags=re.M)]
        chunks = [c for c in chunks if len(c) >= 45]
        if len(chunks) == len(toc):
            out = []
            for t, c in zip(toc, chunks):
                # 段首可能还挂着上一节的小标题，切掉
                c = re.sub(r"^.*?【[^】]{3,40}】", "", c, flags=re.S).strip()
                c = re.sub(r"^重点关注>>\s*", "", c)
                c = re.sub(r"相关阅读.*$", "", c, flags=re.S).strip("，, ")
                # 正文完全不提标题里的词 → 说明这段不是这条的，宁可不要
                if len(c) >= 40 and len(grams(t) & grams(c[:200])) >= 2:
                    out.append({"title": t, "body": c, "it": it})
            if out:
                return out
        # 兜底：按【标题】切
        marks = list(re.finditer(r"【([^】]{3,40})】", rest))
        if len(marks) >= 2:
            out = []
            for i, m in enumerate(marks):
                end = marks[i + 1].start() if i + 1 < len(marks) else len(rest)
                body = re.sub(r"^重点关注>>", "", rest[m.end():end]).strip()
                if len(body) >= 30:
                    out.append({"title": m.group(1).strip(), "body": body, "it": it})
            if out:
                return out
        return [{"title": title, "body": rest, "it": it}]

    return [{"title": title, "body": text, "it": it}]


# ---------------------------------------------------------------- 打分 / 分类 / 去重

def score(st):
    text = st["title"] + " " + st["body"][:700]
    s = 10.0
    for kw, w in IMPACT.items():
        if kw in text:
            s += w * 0.85
    for kw, w in NOISE.items():
        if kw in text:
            s -= w
    for kw, w in SOFT.items():
        if kw in text:
            s -= w * 0.9

    it = st["it"]
    s += SOURCE_WEIGHT.get(it.get("_src", ""), 1.0)

    # 本地性
    if any(k in text for k in LOCAL):
        s += 2.0
    else:
        s -= 7.0

    # 时效
    try:
        age = (date.today() - date.fromisoformat(it["date"])).days
        s += max(0.0, 4.0 - age * 0.6)
    except Exception:  # noqa: BLE001
        pass

    # 有具体日子、有金额、有数字，更像「要去办的事」
    if re.search(r"\d{1,2}月\d{1,2}日", text):
        s += 1.2
    if re.search(r"\d+(?:\.\d+)?\s*(?:元|万元|亿元|%)", text):
        s += 1.0

    # 太短没信息 / 太长是通稿
    if len(st["body"]) < 60:
        s -= 5
    if not st["body"].strip():
        s -= 3
    if len(st["body"]) > 1800:
        s -= 1.5

    # 标题党式长句、无句读的目录残留
    if st["title"].count("，") >= 3:
        s -= 2
    return round(s, 2)


def category_of(st):
    title, body = st["title"], st["body"][:500]
    best, best_score, best_emoji = None, 0, "📌"
    for name, emoji, kws in CATEGORIES:
        n = sum(3 for k in kws if k in title) + sum(1 for k in kws if k in body)
        if n > best_score:
            best, best_score, best_emoji = name, n, emoji
    if best is None or best_score < 2:
        return DEFAULT_CAT[0], DEFAULT_CAT[1]
    return best, best_emoji


def sim(a, b):
    return 0.65 * jac(a["title"], b["title"]) + 0.35 * jac(a["body"][:160], b["body"][:160])


def topics(st):
    hit = set()
    blob = st["title"] + " " + (st["body"] or "")[:220]
    for name, kws in MERGE_TOPICS:
        if any(k in blob for k in kws):
            hit.add(name)
    return hit


def dedupe(stories, thr=0.45):
    kept, dropped = [], []
    for st in sorted(stories, key=lambda x: -x["score"]):
        hit = None
        for k in kept:
            if sim(st, k) >= thr:
                hit = k
                break
            ta, tb = norm(st["title"]), norm(k["title"])
            if ta and tb and (ta in tb or tb in ta) and min(len(ta), len(tb)) >= 6 \
                    and abs(len(ta) - len(tb)) <= 10:
                hit = k
                break
            if k["date"] == st["date"] and topics(st) & topics(k):
                hit = k
                break
            # 跨天的同一件事（同一篇综合推文里两次提到、或前后两天跟进）
            if topics(st) & topics(k):
                try:
                    gap = abs((date.fromisoformat(st["date"]) - date.fromisoformat(k["date"])).days)
                except Exception:  # noqa: BLE001
                    gap = 99
                if gap <= 4:
                    hit = k
                    break
        if hit:
            dropped.append({"title": st["title"], "into": hit["title"], "src": st["it"]["_src"]})
            hit.setdefault("_also", set()).add(st["it"]["_src"])
            continue
        kept.append(st)
    return kept, dropped


# ---------------------------------------------------------------- 抓取

def collect_offline(log=print):
    """不动网络，用上次抓下来的原始数据重算（调排序/排版时用）。"""
    def latest(pat):
        fs = sorted(DATA.glob(pat))
        return json.loads(fs[-1].read_text(encoding="utf-8")) if fs else None
    src = {}
    raw = latest("raw_*.json")
    if raw:
        for it in raw.get("thepaper", []):
            it["_src"] = "thepaper"
        src["thepaper"] = raw.get("thepaper", [])
        src["gov"] = raw.get("gov", [])
        src["bendibao"] = raw.get("bendibao", [])
        for k in ("gov", "bendibao"):
            for it in src[k]:
                it["_src"] = k
    else:
        tp = (latest("thepaper_*.json") or {}).get("items", [])
        for it in tp:
            it["_src"] = "thepaper"
        src["thepaper"] = tp
        news = (latest("news_*.json") or {}).get("items", [])
        src["gov"] = [it for it in news if "bendibao" not in it["url"]]
        src["bendibao"] = [it for it in news if "bendibao" in it["url"]]
        for k in ("gov", "bendibao"):
            for it in src[k]:
                it["_src"] = k
    log(f"  离线读取：澎湃 {len(src['thepaper'])} / 政府网 {len(src['gov'])} / 本地宝 {len(src['bendibao'])}")
    return src


def save_raw(src):
    DATA.mkdir(exist_ok=True)
    p = DATA / f"raw_{date.today():%Y%m%d}.json"
    p.write_text(json.dumps({k: v for k, v in src.items()}, ensure_ascii=False), encoding="utf-8")
    return p


def collect(days, log=print, quick=False):
    src = {}

    def safe(label, fn):
        """单个源挂掉不要拖垮整期：云端跑（GitHub Actions）时网络环境可能和本机不同。"""
        try:
            return fn() or []
        except Exception as exc:  # noqa: BLE001
            log(f"  [warn] {label} 失败：{type(exc).__name__}: {exc}")
            return []

    log("① 南京发布·澎湃号")
    tp = safe("澎湃号", lambda: ft.fetch_list(days, log=log))
    if not quick:
        tp = safe("澎湃正文", lambda: ft.fetch_texts(tp, log=log)) or tp
    for it in tp:
        it["_src"] = "thepaper"
    src["thepaper"] = tp

    log("② 南京市政府网·南京要闻")
    gov = safe("政府网", lambda: fn.fetch_gov_njxx(days, log=log, max_pages=6))
    for it in gov:
        it["_src"] = "gov"
    src["gov"] = gov

    log("③ 本地宝·南京")
    bb = safe("本地宝", lambda: fn.fetch_bendibao(days, log=log))
    for it in bb:
        it["_src"] = "bendibao"
    src["bendibao"] = bb

    # 只给最新的若干条抓正文（限速，少触发风控）
    ng, nb = (14, 10) if not quick else (5, 5)
    log(f"  抓正文：政府网 {min(ng, len(gov))} / 本地宝 {min(nb, len(bb))} 条")
    safe("政府网正文", lambda: fn.enrich_into(gov, ng, log=log))
    safe("本地宝正文", lambda: fn.enrich_into(bb, nb, log=log))
    log(f"  原始数据存到 {save_raw(src).name}")
    return src


# ---------------------------------------------------------------- 渲染

def esc(s):
    return htmllib.escape(str(s if s is not None else ""))


def strong(s):
    """**加粗** → <strong>；顺手把数字和日期点亮。"""
    s = esc(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(\d{1,2}月\d{1,2}日)", r"<em>\1</em>", s)
    s = re.sub(r"(\d+(?:\.\d+)?\s*(?:元/吨|元/升|万元|亿元|元|%|℃))", r"<b>\1</b>", s)
    return s


def render_page(p):
    stories = p["stories"]
    tops = p["highlights"]
    watch = p["watch"]
    st = p["stats"]
    d0, d1 = p["range"]

    lead = p["lead"]

    tops_html = "".join(f"""
  <div class="top">
    <div class="no">{i:02d}</div>
    <div>
      <h3><a href="{esc(t['url'])}" target="_blank" rel="noopener">{esc(t['title'])}</a></h3>
      <p>{strong(t['gist'])}</p>
      <div class="chips"><span class="chip d-{t['rel']}">{t['rel']}</span>
      <span class="chip">{esc(SOURCE_NAME[t['src']])}</span>
      <span class="chip">{t['date'][5:].replace('-', '/')}</span>
      {f'<span class="chip">+{len(t["also"])} 源</span>' if t.get("also") else ''}</div>
    </div>
  </div>""" for i, t in enumerate(tops, 1))

    by_cat = {}
    for s in stories:
        by_cat.setdefault(s["cat"], []).append(s)
    order = [c for c, _, _ in CATEGORIES] + [DEFAULT_CAT[0]]
    cats_html = ""
    for name in order:
        group = by_cat.get(name) or []
        if not group:
            continue
        emoji = next((e for c, e, _ in CATEGORIES if c == name), DEFAULT_CAT[1])
        rows = "".join(f"""
    <div class="item">
      <div class="t"><a href="{esc(s['url'])}" target="_blank" rel="noopener">{esc(s['title'])}</a></div>
      {'' if s['gist'] == s['title'] else f'<div class="s">{strong(s["gist"])}</div>'}
      <div class="m"><span class="chip d-{s['rel']}">{s['rel']}</span>{esc(SOURCE_NAME[s['src']])}
      · {s['date'][5:].replace('-', '/')}</div>
    </div>""" for s in group)
        cats_html += f"""
  <div class="cat">
    <h3>{emoji} {esc(name)}<span class="n">{len(group)} 条</span></h3>{rows}
  </div>"""

    watch_html = "".join(f"""
  <div class="watch">
    <div class="d8">{esc(w['when'])}<small>{esc(w['when_sub'])}</small></div>
    <div>
      <div class="wt"><a href="{esc(w['url'])}" target="_blank" rel="noopener"
        style="text-decoration:none;color:inherit">{esc(w['title'])}</a></div>
      <div class="wd">{strong(w['gist'])}</div>
    </div>
  </div>""" for w in watch)

    drop_html = ""
    if p["dropped"]:
        drop_html = "<details><summary>合并掉的重复（点开）</summary>" + \
            "".join(f"{esc(d['title'][:26])} → {esc(d['into'][:26])}<br>" for d in p["dropped"]) + \
            "</details>"

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light">
<title>南京周报 · {d0[5:].replace('-', '/')}–{d1[5:].replace('-', '/')}</title>
<style>{CSS}</style></head><body>
<div class="wrap">
  <div class="mast">
    <div class="en">Nanjing Weekly</div>
    <h1>南京周报</h1>
    <div class="meta">{d0.replace('-', '.')} — {d1.replace('-', '.')} ｜ 第 <b>{p['issue']}</b> 期 ｜
    只留影响日常生活的那几条</div>
  </div>

  <div class="stats">
    <div><b>{st['raw']}</b><span>抓取条目</span></div>
    <div><b>{st['facts']}</b><span>拆出事实</span></div>
    <div><b>{st['deduped']}</b><span>去重后</span></div>
    <div><b>{st['shown']}</b><span>写入周报</span></div>
  </div>

  <div class="sec"><div class="kicker">Lead</div><h2>本周要闻 <small>真正要留意的 {len(tops)} 件</small></h2></div>
  <div class="rule"></div>
  <p class="lead">{strong(lead)}</p>
  {tops_html}

  <div class="sec"><div class="kicker">Index</div><h2>分类清单 <small>{len(stories)} 条，按影响排</small></h2></div>
  <div class="rule"></div>
  {cats_html}

  <div class="sec"><div class="kicker">Watch</div><h2>本周值得留意 <small>下周可能用得上</small></h2></div>
  <div class="rule"></div>
  {watch_html or '<p style="font-size:13px;color:#6a6056">本周没有需要提前准备的事。</p>'}

  <div class="sec"><div class="kicker">Skip</div><h2>可以忽略 <small>不用点开</small></h2></div>
  <div class="rule"></div>
  <div class="ignore">{strong(p['ignore'])}</div>

  <div class="foot">
    三源合并 · 南京发布·澎湃号 ／ 南京市政府网·南京要闻 ／ 本地宝·南京<br>
    {p['generated_at']} 生成 ｜ 去重：标题＋首段二元组相似度 ≥ 0.45<br>
    {drop_html}
  </div>
</div></body></html>
"""


# ---------------------------------------------------------------- 主流程

def build(days, log=print, quick=False, offline=False, use_llm=True):
    src = collect_offline(log) if offline else collect(days, log=log, quick=quick)
    raw_n = sum(len(v) for v in src.values())
    log(f"  抓取 {raw_n} 条：" + "、".join(f"{SOURCE_SHORT[k]} {len(v)}" for k, v in src.items()))
    if raw_n == 0:
        raise SystemExit("三个源一条都没抓到（多半是网络/风控），本期不生成。")

    facts = []
    for s, items in src.items():
        for it in items:
            for st in split_item(it):
                facts.append({"title": clean_title(st["title"] or it["title"]), "body": st["body"],
                              "url": it["url"], "date": it["date"], "src": s, "it": it})
    log(f"  拆出 {len(facts)} 条事实")

    for f in facts:
        f["score"] = score(f)
        f["cat"], _ = category_of(f)

    kept, dropped = dedupe(facts)
    log(f"  去重后 {len(kept)} 条（合并 {len(dropped)}）")

    kept.sort(key=lambda x: -x["score"])
    shown = kept[:24]

    if shown:
        for s in shown:
            s["rel"] = "高" if s["score"] >= 28 else ("中" if s["score"] >= 20 else "低")
            s["gist"] = one_line(s["body"], 92) or s["title"]

    highlights = [s for s in shown[:5] if s["body"]][:5]

    # ---- 本周值得留意
    today = date.today()
    watch = []
    for s in kept:
        if len(watch) >= 3:
            break
        if s["score"] < 20:
            continue
        blob = s["title"] + " " + s["body"][:800]
        when, sub = watch_hint(blob, today)
        if not when:
            continue
        watch.append({"title": s["title"], "gist": one_line(s["body"], 96), "url": s["url"],
                      "when": when, "when_sub": sub})

    noise_hits = sum(1 for s in kept if any(k in s["title"] for k in NOISE))
    noise_types = str(noise_hits) if noise_hits else "一批"
    ignore = ("省党代会与各级会议的程序性报道、领导会见和调研、各类榜单与“获评”消息、"
              "企业签约与项目揭牌，以及澎湃号里转来的全国性健康科普、热搜八卦"
              f"——这周这类有 {noise_types} 条，直接划过即可。")

    lead_bits = [s["title"] for s in highlights[:3]]
    short = []
    for t in lead_bits:
        t = re.sub(r"[（(][^）)]{0,20}[）)]", "", t).strip("，、 ")
        t = re.split(r"[？！。，、：]", t)[0]
        short.append(t[:13].rstrip("，、…"))
    rest = max(0, len(kept) - len(shown))
    lead = (f"这周真正和你有关的，是{'、'.join('**' + x + '**' for x in short)}。"
            f"其余 {rest} 条多是会议、签约、榜单一类——每天都在更新，看完也用不上。")

    d1 = date.today()
    d0 = d1 - timedelta(days=days - 1)

    if use_llm:
        shown, lead, ignore = polish_with_llm(shown, lead, ignore, log=log)

    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "issue": d1.strftime("%Y%m%d"),
        "range": [d0.isoformat(), d1.isoformat()],
        "stats": {"raw": raw_n, "facts": len(facts), "deduped": len(kept), "shown": len(shown)},
        "lead": lead,
        "stories": [slim(s) for s in shown],
        "highlights": [slim(s) for s in highlights],
        "watch": watch,
        "ignore": ignore,
        "dropped": dropped,
    }
    return payload


def slim(s):
    return {"title": s["title"], "gist": s["gist"], "url": s["url"], "date": s["date"],
            "src": s["src"], "cat": s["cat"], "rel": s["rel"], "score": s["score"],
            "also": sorted(s.get("_also") or [])}


# ---------------------------------------------------------------- DeepSeek 润色层
#
# 规则负责「找得全、排得准」：抓取、拆条、去重、打分都是确定性计算，不吃 token、不会漂。
# DeepSeek 只负责「写得像人话」：一句话核心、整期导语、哪些可以忽略。
# 没有 key 或调用失败时整层跳过，退回规则版文案——所以仓库里没配 key 也能跑。

LLM_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/") + "/chat/completions"
LLM_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat")

LLM_SYSTEM = """你是南京本地新闻编辑，读者是在南京上学的大学生。你的任务只有两件：

1. 把每条消息压成一句 40 字以内、看得懂、有信息量的话。要求：
   - 保留最关键的动词和数字（时间、价格、路段、名额、截止日）；
   - 不说「据悉/日前/近日/记者了解到」这类空话，不复述标题；
   - 如果这条对学生没用，就老实写出它讲了什么，不必硬吹重要性。
2. 给整期写一句导语（110 字以内）：先说这周最要紧的 2-3 件事，再用半句交代其余多是会议、签约、榜单一类。可以用 **加粗** 标 2-3 个关键词，不要分点、不要小标题。

判定相关度时按「在南京上学的学生」来想：公交地铁、天气预警、办事截止、消费补贴、校园通知 = 高；
活动展览、城市变化 = 中；产业、招商、榜单、科研、领导活动 = 低。

只输出 JSON，不要解释。"""


def _llm_key():
    key = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
    if key:
        return key
    cfg = Path(__file__).parent / "config.json"
    try:
        return (json.loads(cfg.read_text(encoding="utf-8")).get("deepseek_api_key") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _llm_call(payload, key, timeout=120):
    req = urllib.request.Request(
        LLM_URL,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]


def polish_with_llm(stories, lead, ignore, log=print):
    """返回 (stories, lead, ignore)；任一环节不成就原样返回。"""
    key = _llm_key()
    if not key:
        log("  [llm] 没配 DEEPSEEK_API_KEY，跳过润色（用规则版文案）")
        return stories, lead, ignore

    items = [{
        "i": i,
        "title": s["title"],
        "cat": s["cat"],
        "rel": s["rel"],
        "gist": s["gist"],
        "body": (s["body"] or "")[:260],
    } for i, s in enumerate(stories)]

    user = (
        "这周筛出来的条目如下（已按重要性排好序）。请照格式输出：\n"
        '{"lead": "...", "items": [{"i": 0, "gist": "...", "rel": "高"}], "ignore": "..."}\n'
        "items 必须覆盖每一条，i 用给定的序号，gist ≤40 字，rel 只能是 高/中/低；"
        "ignore 用一句话（≤60 字）说清哪些类型的条目可以不看。\n\n"
        f"现在的导语是：{lead}\n\n"
        f"条目：{json.dumps(items, ensure_ascii=False)}"
    )

    try:
        raw = _llm_call({
            "model": LLM_MODEL,
            "messages": [{"role": "system", "content": LLM_SYSTEM},
                         {"role": "user", "content": user}],
            "temperature": 0.3,
            "max_tokens": 2400,
            "response_format": {"type": "json_object"},
        }, key)
        data = json.loads(re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip())
    except Exception as exc:  # noqa: BLE001
        log(f"  [llm] 调用失败，退回规则版：{type(exc).__name__}: {exc}")
        return stories, lead, ignore

    got = {int(x["i"]): x for x in data.get("items", []) if str(x.get("i", "")).isdigit()}
    fixed = 0
    for i, s in enumerate(stories):
        x = got.get(i)
        if not x:
            continue
        g = re.sub(r"\s+", "", str(x.get("gist") or ""))
        g = g.replace("**", "").strip("，,。 ")
        if 6 <= len(g) <= 60:
            s["gist"] = g
            fixed += 1
        if x.get("rel") in ("高", "中", "低"):
            s["rel"] = x["rel"]

    new_lead = str(data.get("lead") or "").strip()
    if 20 <= len(new_lead) <= 200:
        lead = new_lead.replace("\n", " ")

    new_ignore = str(data.get("ignore") or "").strip()
    if 8 <= len(new_ignore) <= 90:
        ignore = new_ignore

    log(f"  [llm] {LLM_MODEL} 改写了 {fixed}/{len(stories)} 条一句话 + 导语")
    return stories, lead, ignore


def p_noise_summary(dropped, kept):
    n = len([s for s in kept if s.get("_noise")])
    return n if n else "一部分"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--render-cache", action="store_true")
    ap.add_argument("--offline", action="store_true", help="用上次抓的原始数据重算")
    ap.add_argument("--no-llm", action="store_true", help="不调 DeepSeek，用规则版文案")
    ap.add_argument("--debug", action="store_true", help="打印完整排序")
    args = ap.parse_args()
    log = lambda m: print(m, flush=True)

    DATA.mkdir(exist_ok=True)
    (DOCS / "archive").mkdir(parents=True, exist_ok=True)
    cache = DATA / f"weekly_{date.today():%Y%m%d}.json"

    if args.render_cache:
        payload = json.loads(cache.read_text(encoding="utf-8"))
        log(f"读缓存 {cache}")
    else:
        payload = build(args.days, log=log, quick=args.quick, offline=args.offline,
                        use_llm=not args.no_llm)
        cache.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"写出 {cache}")

    page = render_page(payload)
    (DOCS / "index.html").write_text(page, encoding="utf-8")
    (DOCS / "archive" / f"{payload['issue']}.html").write_text(page, encoding="utf-8")
    log(f"页面 {DOCS / 'index.html'}（{len(page)} 字节）")
    log(f"统计 {payload['stats']}")
    if args.debug:
        for s in payload["stories"]:
            log(f"  {s['score']:>6} {s['rel']} [{s['cat']}] {s['title'][:34]}")
        for w in payload["watch"]:
            log(f"  ★ {w['when']} {w['title'][:30]}")


if __name__ == "__main__":
    sys.exit(main())
