# -*- coding: utf-8 -*-
"""
铜资讯推送 · GitHub Actions 单次运行脚本
每轮:抓取(SMM/Mysteel/长江有色/上海金属网SHMET) → 铜关键词过滤 → 去重(seen.json 由 workflow 提交回仓库持久化)
→ 智谱 GLM-4-Flash 免费模型生成摘要(未配置 key 时降级为提取式) → 飞书群机器人推送(附链接)
仅标准库,无第三方依赖。

配置(GitHub Secrets 或环境变量):
    ZHIPU_API_KEY   智谱 API Key(免费,glm-4-flash)
    FEISHU_WEBHOOK  飞书群自定义机器人 Webhook
"""
import gzip
import json
import os
import re
import ssl
import sys
import time
import urllib.request
import zlib
import hashlib
import hmac
import base64
from datetime import datetime, timedelta

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(BASE_DIR, "seen.json")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

MAX_PUSH = 20          # 单条飞书消息最多条数
MAX_SUMMARY = 25       # 最多用模型摘要的条数
CU_KEYWORDS = [
    "铜", "copper", "LME", "沪铜", "伦铜", "电解铜", "废铜", "铜精矿",
    "铜矿", "铜价", "铜杆", "铜管", "铜板带", "铜棒", "铜箔", "铜带",
    "精炼铜", "阴极铜", "铜冶炼", "ICSG",
]
CU_EXCLUDE = ["铜鼓", "铜雕", "铜像", "铜陵提示", "青铜峡", "价格汇总", "价格一览", "价格快报"]


def env_cfg(name, default=""):
    return os.environ.get(name, default).strip()


def fetch(url, timeout=20):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept-Encoding": "gzip, deflate",
    })
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        elif raw[:1] == b"\x78":
            try:
                raw = zlib.decompress(raw)
            except Exception:
                pass
    for enc in ("utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def strip_tags(html):
    html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    html = re.sub(r"<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", html).strip()


# ---------------- 数据源 ----------------

def parse_smm(html):
    out = []
    for m in re.finditer(r"href='(https://news\.smm\.cn/news/[A-Z0-9]+)'[^>]*title=\"([^\"]{6,120})\"", html):
        out.append({"source": "SMM上海有色网", "title": m.group(2).strip(), "url": m.group(1)})
    return out


def parse_mysteel(html):
    out, seen = [], set()
    for m in re.finditer(
        r'href="(https://[a-z]+\.mysteel\.com/(?:a|p)/\d+/[A-F0-9]+\.html)"[^>]*?(?:title="([^"]+)")?[^>]*>([^<]{6,120})<',
        html,
    ):
        url, t1, t2 = m.group(1), (m.group(2) or "").strip(), m.group(3).strip()
        title = t1 or t2
        if title and url not in seen:
            seen.add(url)
            out.append({"source": "Mysteel我的钢铁", "title": title, "url": url})
    return out


def parse_ccmn(html):
    out, seen = [], set()
    for m in re.finditer(r'href="((?:https?://[a-z.]*ccmn\.cn)?/news/[^"]+\.html)"[^>]*>([^<]{8,120})<', html):
        url = m.group(1)
        if not url.startswith("http"):
            url = "https://www.ccmn.cn" + url
        title = m.group(2).strip()
        if title and url not in seen:
            seen.add(url)
            out.append({"source": "长江有色金属网", "title": title, "url": url})
    return out


def fetch_shmet_items():
    api = "https://app253.shmet.com/mapi/rest/news/v2/queryNewsflashList"
    body = json.dumps({"currentPage": 1, "pageSize": 30}).encode("utf-8")
    req = urllib.request.Request(api, data=body, headers={
        "User-Agent": UA, "Content-Type": "application/json",
        "Origin": "https://app253.shmet.com", "Referer": "https://app253.shmet.com/NewsFlash",
    }, method="POST")
    with urllib.request.urlopen(req, timeout=15, context=CTX) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("code") != "000000":
        raise RuntimeError(f"SHMET API code={data.get('code')}")
    out = []
    for it in (data.get("data") or {}).get("dataList") or []:
        text = strip_tags(re.sub(r"<br\s*/?>", " ", it.get("contentText") or ""))
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            continue
        m = re.match(r"【([^】]+)】", text)
        head = m.group(0) if m else ""
        rest = text[m.end():] if m else text
        title = (head + rest[:44] + ("…" if len(rest) > 44 else "")).strip()
        out.append({
            "source": "上海金属网SHMET",
            "title": title,
            "url": f"https://app253.shmet.com/NewsFlashShare?newsId={it.get('newsId')}",
            "fulltext": text[:300],
        })
    return out


SOURCES = [
    ("SMM", lambda: parse_smm(fetch("https://www.smm.cn/"))),
    ("Mysteel有色", lambda: parse_mysteel(fetch("https://youse.mysteel.com/"))),
    ("Mysteel铜", lambda: parse_mysteel(fetch("https://tong.mysteel.com/"))),
    ("长江有色", lambda: parse_ccmn(fetch("https://www.ccmn.cn/"))),
    ("SHMET", fetch_shmet_items),
]


def is_copper(text):
    if any(x in text for x in CU_EXCLUDE):
        return False
    t = text.lower()
    return any(k.lower() in t for k in CU_KEYWORDS)


# ---------------- 摘要:智谱 GLM-4-Flash(免费) ----------------

def zhipu_auth(api_key):
    """新版单段 key 直接 Bearer;旧版 'id.secret' 走 JWT(HS256)"""
    if "." not in api_key:
        return f"Bearer {api_key}"
    try:
        key_id, secret = api_key.split(".", 1)
        b = lambda d: base64.urlsafe_b64encode(d).rstrip(b"=").decode()
        header = b(json.dumps({"alg": "HS256", "sign_type": "SIGN"}).encode())
        now = int(time.time())
        payload = b(json.dumps({"api_key": key_id, "exp": now + 3600, "timestamp": now}).encode())
        sig = b(hmac.new(secret.encode(), f"{header}.{payload}".encode(), hashlib.sha256).digest())
        return f"{header}.{payload}.{sig}"
    except Exception:
        return f"Bearer {api_key}"


def llm_summarize(api_key, text):
    body = json.dumps({
        "model": "glm-4-flash",
        "messages": [
            {"role": "system", "content": "你是铜市场资讯编辑,只输出简短概括,不要解释。"},
            {"role": "user", "content": "用不超过40个汉字概括这条铜市场快讯的核心信息(事件主体+关键数据/变化),只输出概括本身:\n" + text[:500]},
        ],
        "temperature": 0.2, "max_tokens": 100, "stream": False,
    }).encode("utf-8")
    req = urllib.request.Request(
        "https://open.bigmodel.cn/api/paas/v4/chat/completions", data=body,
        headers={"Content-Type": "application/json", "Authorization": zhipu_auth(api_key)}, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        d = json.loads(resp.read().decode("utf-8"))
    return d["choices"][0]["message"]["content"].strip()[:60]


def extractive(it):
    t = re.sub(r"^【[^】]+】", "", it["title"]).strip()
    return t[:38]


# ---------------- 飞书 ----------------

def feishu_send(webhook, text):
    body = json.dumps({"msg_type": "text", "content": {"text": text}}).encode("utf-8")
    req = urllib.request.Request(webhook, data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        d = json.loads(resp.read().decode("utf-8"))
    if d.get("code") not in (0, None):
        raise RuntimeError(f"feishu code={d.get('code')} msg={d.get('msg')}")


# ---------------- 主流程 ----------------

def main():
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    api_key = env_cfg("ZHIPU_API_KEY")
    webhook = env_cfg("FEISHU_WEBHOOK")

    # 去重状态(由 workflow 提交回仓库,跨运行持久)
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            seen = json.load(f)
    except Exception:
        seen = {}
    cutoff = (now - timedelta(days=14)).strftime("%Y-%m-%d")
    seen = {k: v for k, v in seen.items() if str(v) >= cutoff}

    fetched, errors, pool = {}, [], {}
    for name, fetcher in SOURCES:
        try:
            items = fetcher()
            fetched[name] = len(items)
            for it in items:
                full = it.pop("fulltext", "") if "fulltext" in it else ""
                probe = full or it["title"]
                if full:
                    it["_fulltext"] = full
                if is_copper(it["title"]) or is_copper(probe):
                    pool.setdefault(it["url"], it)
        except Exception as e:
            errors.append(f"{name}: {type(e).__name__}: {e}")
            fetched[name] = -1
            print(f"[warn] {name}: {e}")

    seen_titles, new_items = set(), []
    for url, it in pool.items():
        norm = re.sub(r"\s+", "", it["title"])[:40]
        if norm in seen_titles:
            continue
        seen_titles.add(norm)
        if url not in seen:
            seen[url] = today
            new_items.append(it)

    print(f"[info] fetched={fetched} pool={len(pool)} new={len(new_items)}")

    # 摘要
    model_used = None
    if api_key and new_items:
        for it in new_items[:MAX_SUMMARY]:
            text = (it.get("_fulltext", "") + " " + it["title"]).strip()[:500]
            try:
                s = llm_summarize(api_key, text)
                if s:
                    it["summary"] = s
                    model_used = "glm-4-flash"
            except Exception as e:
                print(f"[warn] llm summarize: {e}; 后续条目降级提取式")
                break
    if not model_used:
        model_used = "extractive"
    for it in new_items:
        it.setdefault("summary", extractive(it))

    # 飞书推送
    pushed = False
    if webhook and new_items:
        lines = [f"🔔 铜资讯推送({now.strftime('%Y-%m-%d %H:%M')},共{len(new_items)}条)", ""]
        for n, it in enumerate(new_items[:MAX_PUSH], 1):
            lines.append(f"{n}.【{it['source']}】{it['title'][:60]}")
            lines.append(f"摘要:{it['summary']}")
            lines.append(f"链接:{it['url']}")
            lines.append("")
        extra = len(new_items) - MAX_PUSH
        if extra > 0:
            lines.append(f"另有{extra}条日常类未列出")
        feishu_send(webhook, "\n".join(lines))
        pushed = True
        print(f"[info] pushed {min(len(new_items), MAX_PUSH)} items to feishu")
    elif not webhook:
        print("[warn] FEISHU_WEBHOOK 未配置,跳过推送")

    # 保存状态(由 workflow 提交回仓库)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(seen, f, ensure_ascii=False)

    print(f"[done] pushed={pushed} model={model_used} errors={errors or '无'}")


if __name__ == "__main__":
    main()
