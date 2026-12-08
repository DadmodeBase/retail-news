"""
news_fetcher.py
RSSフィードからニュースを収集し、除外ルール（URL・イベント・PR・新規出店）を適用するモジュール。
"""

import datetime
import html
import re
import unicodedata

import feedparser
import requests
import urllib3

import config


def _norm(text):
    """全角/半角・大文字/小文字の揺れを吸収した比較用文字列"""
    return unicodedata.normalize("NFKC", text or "").upper()


def _contains_any(text, words):
    return any(_norm(w) in text for w in words)


def _clean_summary(raw_html, max_len=320):
    """RSSのsummaryからHTMLタグや余分な空白を除去し、プロンプト用に整形する"""
    if not raw_html:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw_html)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[:max_len].rstrip() + "…"
    return text


# ---------------------------------------------------------------------------
# 除外判定
# ---------------------------------------------------------------------------
def is_store_opening(title):
    """新規出店・オープン系のニュースかどうか（タイトルで判定）"""
    t = _norm(title)
    for w in config.STORE_OPENING_IGNORE:
        t = t.replace(_norm(w), "")

    if _contains_any(t, config.STORE_OPENING_WORDS):
        return True
    if _contains_any(t, config.STORE_CONTEXT_OPENING_WORDS) and _contains_any(t, config.STORE_CONTEXT_WORDS):
        return True
    return False


def exclusion_reason(entry):
    """除外理由を返す（除外しない場合は None）"""
    title = entry.get("title", "")
    link_l = (entry.get("link", "") or "").lower()
    text = _norm(title + " " + entry.get("summary", ""))

    if any(p in link_l for p in config.EXCLUDE_URL_PATTERNS):
        return "URL除外"
    if is_store_opening(title):
        return "新規出店"
    if _contains_any(text, config.EXCLUDE_KEYWORDS):
        return "イベント/PR"
    return None


def _matches_prtimes(entry):
    text = _norm(entry.get("title", "") + " " + entry.get("summary", ""))
    return _contains_any(text, config.PRTIMES_KEYWORDS)


# ---------------------------------------------------------------------------
# 取得（フィード単位のメモリキャッシュ付き）
# ---------------------------------------------------------------------------
def _fetch_feed_entries(url, cache):
    """フィードを1度だけHTTP取得してキャッシュする。SSLエラー時のみ検証なしへフォールバック。"""
    if url in cache:
        return cache[url]

    headers = {"User-Agent": config.USER_AGENT}
    resp = None
    try:
        resp = requests.get(url, headers=headers, timeout=15)
    except requests.exceptions.SSLError:
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        try:
            resp = requests.get(url, headers=headers, verify=False, timeout=15)
        except Exception as e:
            print(f"[警告] フィード取得に失敗しました ({url}): {e}")
    except Exception as e:
        print(f"[警告] フィード取得に失敗しました ({url}): {e}")

    entries = []
    if resp is not None:
        if resp.status_code == 200:
            entries = list(feedparser.parse(resp.content).entries)
        else:
            print(f"[警告] フィード取得でHTTP {resp.status_code} が返りました: {url}")

    cache[url] = entries
    return entries


def _entry_date_jst(entry):
    t = entry.get("published_parsed") or entry.get("updated_parsed")
    if not t:
        return None
    try:
        return datetime.datetime(*t[:6], tzinfo=datetime.timezone.utc).astimezone(config.JST).date()
    except Exception:
        return None


def _collect(feeds, days, history, now_jst, feed_cache, ignore_dates=False, stats=None):
    target_dates = {(now_jst - datetime.timedelta(days=i)).date() for i in range(0, days + 1)}
    seen = set(history)
    articles = []

    for url in feeds:
        entries = _fetch_feed_entries(url, feed_cache)
        is_prtimes = "prtimes.jp" in url
        count = 0
        for entry in entries:
            title = entry.get("title", "").strip()
            if not title or title in seen:
                continue

            reason = exclusion_reason(entry)
            if reason:
                if stats is not None:
                    stats.setdefault(reason, []).append(title)
                continue
            if is_prtimes and not _matches_prtimes(entry):
                continue
            if not ignore_dates and _entry_date_jst(entry) not in target_dates:
                continue

            articles.append({
                "title": title,
                "link": entry.get("link", ""),
                "summary": _clean_summary(entry.get("summary", "")),
            })
            seen.add(title)
            count += 1
            if count >= config.MAX_ARTICLES_PER_FEED:
                break
    return articles


def fetch_latest_news(feeds, target_days, history, now_jst):
    """ニュースを収集する。0件のときはキャッシュを再利用しながら段階的に条件を広げる。"""
    print(f"ニュースを収集しています（当日を含む直近{target_days}日間）...")
    stats = {}
    feed_cache = {}
    all_feeds = list(dict.fromkeys(feeds + config.ALL_FALLBACK_FEEDS))

    attempts = [("メインフィード", feeds, target_days, False)]
    if len(all_feeds) > len(feeds):
        attempts.append(("予備フィード追加", all_feeds, target_days, False))
    attempts.append(("期間を拡張", all_feeds, target_days + 2, False))
    attempts.append(("日付不問", all_feeds, target_days, True))

    articles = []
    for i, (label, fds, days, ignore_dates) in enumerate(attempts):
        if i > 0:
            print(f"[フォールバック {i}] {label}で再探索します...")
        articles = _collect(fds, days, history, now_jst, feed_cache, ignore_dates, stats)
        if articles:
            break

    for reason, titles in stats.items():
        uniq = list(dict.fromkeys(titles))
        print(f"  除外（{reason}）: {len(uniq)}件")
        if reason in ("新規出店", "URL除外"):
            for t in uniq[:8]:
                print(f"    - {t}")

    print(f"新規記事を {len(articles)} 件取得しました。")
    return articles
