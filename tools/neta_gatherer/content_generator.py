"""
content_generator.py
Gemini API でデイリーレポート・週間まとめ・X投稿案を生成し、note用タグを構築するモジュール。
"""

import datetime
import json
import os
import random
import re
import time

from google import genai
from google.genai import types

import config

_client = None
_preferred_model = None

_REPORT_SCHEMA = types.Schema(
    type=types.Type.OBJECT,
    properties={
        "article_title": types.Schema(
            type=types.Type.STRING,
            description="対象企業名・サービス名を【】で囲んで冒頭に付けた記事タイトル",
        ),
        "target_entities": types.Schema(
            type=types.Type.ARRAY,
            items=types.Schema(type=types.Type.STRING),
            description="記事で取り上げた具体的な企業名・サービス名のみの配列（1要素につき1社・1サービス）",
        ),
        "daily_report": types.Schema(
            type=types.Type.STRING,
            description="記事タイトルを冒頭に含めないレポート本文（小見出しは ### を使用）",
        ),
    },
    required=["article_title", "target_entities", "daily_report"],
)


def _model_option(model, key, default=None):
    return getattr(config, "GEMINI_MODEL_OPTIONS", {}).get(model, {}).get(key, default)


def _http_options(timeout_ms=None):
    default_timeout = getattr(config, "GEMINI_HTTP_TIMEOUT_MS", 35000)
    return types.HttpOptions(
        timeout=timeout_ms if timeout_ms is not None else default_timeout,
        retry_options=types.HttpRetryOptions(attempts=1),
    )


def _get_client():
    global _client
    if _client is None:
        default_timeout = getattr(config, "GEMINI_HTTP_TIMEOUT_MS", 35000)
        opts = getattr(config, "GEMINI_MODEL_OPTIONS", {})
        max_timeout = max(
            [default_timeout, *(o.get("timeout_ms", 0) for o in opts.values() if isinstance(o, dict))]
        )
        _client = genai.Client(api_key=config.GEMINI_API_KEY, http_options=_http_options(max_timeout))
    return _client


def _generate(contents, response_schema=None, task="report", max_retries_per_model=2, delay=2):
    """過負荷時はリトライし、ダメなら次の候補モデルへ自動フォールバックする。"""
    global _preferred_model
    client = _get_client()
    last_exc = None

    models = list(config.GEMINI_MODELS)
    if _preferred_model and _preferred_model in models:
        models = [_preferred_model] + [m for m in models if m != _preferred_model]

    for model in models:
        timeout_ms = _model_option(model, "timeout_ms", getattr(config, "GEMINI_HTTP_TIMEOUT_MS", 35000))
        thinking_key = "report_thinking_level" if task == "report" else "x_post_thinking_level"
        thinking_level = _model_option(model, thinking_key)
        thinking_retried_without_cfg = False

        print(
            f"Gemini API 呼び出し中 (モデル: {model}, 思考: {thinking_level or 'default'}, "
            f"タイムアウト: {timeout_ms // 1000}秒)..."
        )
        for attempt in range(max_retries_per_model):
            cfg_kwargs = {"http_options": _http_options(timeout_ms)}
            if response_schema is not None:
                cfg_kwargs["response_mime_type"] = "application/json"
                cfg_kwargs["response_schema"] = response_schema
            if thinking_level:
                cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=thinking_level)
            cfg = types.GenerateContentConfig(**cfg_kwargs)
            try:
                resp = client.models.generate_content(model=model, contents=contents, config=cfg)
                _preferred_model = model
                return resp
            except Exception as e:
                last_exc = e
                msg = str(e).upper()
                if (
                    thinking_level
                    and not thinking_retried_without_cfg
                    and "INVALID_ARGUMENT" in msg
                    and "THINKING" in msg
                ):
                    print(f"[注意] モデル「{model}」の thinking_config 指定が無効なため、デフォルト設定で再試行します。")
                    thinking_level = None
                    thinking_retried_without_cfg = True
                    continue
                if any(k in msg for k in ["404", "NOT_FOUND", "NOT FOUND", "UNKNOWN MODEL"]):
                    print(f"[注意] モデル「{model}」は利用できません。次の候補へ切り替えます。")
                    break
                if any(k in msg for k in ["429", "RESOURCE_EXHAUSTED", "QUOTA"]):
                    print(f"[注意] モデル「{model}」はクォータ制限に達しました。次の候補へ切り替えます。")
                    break
                if any(k in msg for k in ["504", "DEADLINE_EXCEEDED", "TIMEOUT", "TIMED OUT"]):
                    print(f"[注意] モデル「{model}」がタイムアウトしました。次の候補へ切り替えます。")
                    break
                temporary = any(k in msg for k in ["503", "UNAVAILABLE", "HIGH DEMAND", "TEMPORARY"])
                if temporary and attempt < max_retries_per_model - 1:
                    wait = delay * (2 ** attempt)
                    print(f"[警告] {model} が高負荷です。{wait}秒後に再試行します ({attempt + 1}/{max_retries_per_model})")
                    time.sleep(wait)
                    continue
                print(f"[警告] {model} のリクエストに失敗しました: {e}")
                time.sleep(1)
                break
    raise last_exc or RuntimeError("Gemini API の呼び出しに失敗しました")


def _parse_report_json(text):
    """{"article_title", "daily_report", "target_entities"} を取り出し、重複タイトルを除去する"""
    raw = (text or "").strip()
    data = None
    try:
        data = json.loads(raw)
    except Exception:
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            try:
                data = json.loads(m.group())
            except Exception as e:
                print(f"[エラー] Geminiの出力をJSONとして解析できませんでした: {e}")
                return None
        else:
            print("[エラー] Geminiの出力にJSONオブジェクトが含まれていません。")
            return None

    title = (data.get("article_title") or "").strip()
    body = (data.get("daily_report") or "").strip()
    if not title or not body:
        return None
    if body.startswith(title):
        body = body[len(title):].strip()

    raw_entities = data.get("target_entities")
    entities = []
    if isinstance(raw_entities, list):
        for item in raw_entities:
            if isinstance(item, str) and item.strip():
                entities.append(item.strip())
    return {"article_title": title, "daily_report": body, "target_entities": entities}


def _format_articles_context(articles):
    """ニュース一覧（タイトル・URL・概要文）をプロンプト用テキストへ整形する"""
    blocks = []
    for idx, a in enumerate(articles, 1):
        title = a.get("title", "").strip()
        link = a.get("link", "").strip()
        summary = (a.get("summary") or "").strip()
        if summary:
            blocks.append(f"[{idx}] {title}\nURL: {link}\n概要: {summary}")
        else:
            blocks.append(f"[{idx}] {title}\nURL: {link}")
    return "\n\n".join(blocks)


# ---------------------------------------------------------------------------
# 文体検証・改行整形
# ---------------------------------------------------------------------------
_OPEN_BRACKETS = set("「『（(")
_CLOSE_BRACKETS = set("」』）)")
_POLITE_END_RE = re.compile(r"(?:です|ます|ました|ません|でしょう|ください|でしょうか|ございます)$")


def _split_sentences_jp(text):
    """括弧の入れ子深度を考慮し、深度0の句点「。」ごとに文へ分割する"""
    s = (text or "").strip()
    if not s:
        return []
    sentences = []
    buf = []
    depth = 0
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        buf.append(ch)
        if ch in _OPEN_BRACKETS:
            depth += 1
        elif ch in _CLOSE_BRACKETS and depth > 0:
            depth -= 1
        elif ch == "。" and depth == 0:
            while i + 1 < n and s[i + 1] in _CLOSE_BRACKETS:
                i += 1
                buf.append(s[i])
            seg = "".join(buf).strip()
            if seg:
                sentences.append(seg)
            buf = []
        i += 1
    rest = "".join(buf).strip()
    if rest:
        sentences.append(rest)
    return sentences


def _group_sentences(sentences):
    """文リストを2〜3文ずつの段落にまとめる（5文→2+3、6文→2+2+2、7文→2+2+3）"""
    n = len(sentences)
    if n <= 3:
        return [sentences] if sentences else []
    if n == 4:
        return [sentences[:2], sentences[2:]]
    groups = []
    i = 0
    while i < n:
        rem = n - i
        if rem == 3:
            groups.append(sentences[i:i + 3])
            break
        groups.append(sentences[i:i + 2])
        i += 2
    return groups


def _format_section_text(section_lines):
    """見出し・URLを除いた本文ブロックを、句点ごと改行＋2〜3文ごとの空行へ整形する"""
    raw_block = "\n".join(section_lines).strip()
    if not raw_block:
        return []
    raw_paras = [p.strip() for p in re.split(r"\n\s*\n", raw_block) if p.strip()]
    parsed_paras = []
    for p in raw_paras:
        joined = "".join(line.strip() for line in p.splitlines() if line.strip())
        sents = _split_sentences_jp(joined)
        if sents:
            parsed_paras.append(sents)
    if not parsed_paras:
        return []

    total_sents = sum(len(p) for p in parsed_paras)
    single_sent_paras = sum(1 for p in parsed_paras if len(p) == 1)
    need_regroup = (
        (total_sents >= 4 and single_sent_paras > len(parsed_paras) / 2)
        or any(len(p) >= 5 for p in parsed_paras)
    )
    if need_regroup:
        all_sents = [sent for p in parsed_paras for sent in p]
        groups = _group_sentences(all_sents)
    else:
        groups = parsed_paras
    return ["\n".join(g) for g in groups]


def _format_report_body(body_text):
    """見出し・URL行を独立ブロックとして保持しつつ、本文の改行・段落を整える"""
    normalized = (body_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return ""
    blocks = []
    text_buf = []

    def _flush_buf():
        if text_buf:
            blocks.extend(_format_section_text(text_buf))
            text_buf.clear()

    for line in normalized.split("\n"):
        stripped = line.strip()
        if stripped.startswith("### ") or re.match(r"^https?://\S+$", stripped):
            _flush_buf()
            blocks.append(stripped)
        else:
            text_buf.append(line)
    _flush_buf()
    return "\n\n".join(blocks)


def _is_polite_style(body_text):
    """見出し・URL行を除く本文の句点終わり文のうち、7割以上が敬体（です・ます調）か判定する"""
    prose_lines = []
    for line in (body_text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith("### ") or re.match(r"^https?://\S+$", stripped):
            continue
        prose_lines.append(stripped)
    sents = _split_sentences_jp("".join(prose_lines))
    ended_sents = [s for s in sents if "。" in s]
    if len(ended_sents) < 4:
        return True
    polite_count = 0
    for s in ended_sents:
        core = s.rstrip("".join(_CLOSE_BRACKETS)).rstrip("。")
        if _POLITE_END_RE.search(core):
            polite_count += 1
    return (polite_count / len(ended_sents)) >= 0.7


def _generate_report_with_style_guard(prompt):
    """レポートを生成・整形し、常体になっていた場合は敬体指定を強めて1回だけ再生成する"""
    result = _parse_report_json(_generate(prompt, response_schema=_REPORT_SCHEMA, task="report").text)
    if not result:
        return None
    result["daily_report"] = _format_report_body(result["daily_report"])
    if _is_polite_style(result["daily_report"]):
        return result

    print("[警告] 生成記事が常体（だ・である調）になったため、敬体（です・ます調）で再生成します...")
    retry_prompt = (
        prompt
        + "\n\n【重要・再指示】\n"
        + "直前の出力が「だ・である調（常体）」になっていました。"
        + "必ずすべての文末を「です・ます・ました・でしょう」などの敬体（です・ます調）に統一して書き直してください。\n"
    )
    retry_result = _parse_report_json(_generate(retry_prompt, response_schema=_REPORT_SCHEMA, task="report").text)
    if not retry_result:
        return result
    retry_result["daily_report"] = _format_report_body(retry_result["daily_report"])
    return retry_result


# ---------------------------------------------------------------------------
# デイリーレポート
# ---------------------------------------------------------------------------
def generate_daily_report(articles):
    print("Geminiでレポートを生成しています...")
    context = _format_articles_context(articles)
    prompt = f"""
あなたはフィールドマーケティングの専門家です。以下の最新ニュースから3つのトピックスを選び、デイリーレポートを作成してください。

【トピック選定ルール（厳守）】
- 【厳禁】店舗の新規出店・開店・オープン・新設・移転・開業に関するニュースは、旗艦店・新業態・1号店・話題店であっても一切選定しないでください。
- 【厳禁】イベント案内、セミナー・ウェビナー案内、展示会出展、参加者募集、一時的なキャンペーン告知等のPR記事は選定しないでください。
- 「企業の事業戦略、業態転換、業務提携・M&A、現場DX、新MD・商品戦略、物流・配送網強化、サプライチェーン改革」に関するニュースを選定してください。
- ドラッグストア・調剤併設・薬局関連（ウエルシア、ツルハ、マツキヨ、スギ薬局、コスモス等）のニュースが含まれている場合は、少なくとも1つは優先的に選出してください。

【ニュースソース】
{context}

【アウトプット構成ルール】
- `article_title`: トピックで取り上げた対象企業名・サービス名のみを【】で囲み、`／` 区切りで冒頭に付けた魅力的な記事タイトル（例: 【イオン／ファミマ／コープ】...）
- `target_entities`: 記事の主な対象となる具体的な企業名・サービス名のみの配列（1要素につき必ず1社・1サービスずつ独立させること。業態名や「ドラッグストア」「物流DX」等の一般名詞は含めない）
- `daily_report`: 記事本文（※記事タイトルは本文冒頭に含めず、全体概要から書き始めてください）

【本文（daily_report）の構成】
1. 全体概要：3つのトピックを俯瞰した導入文（150〜200文字程度）。
2. 空行
3. 各トピック（3セット）：
    - トピックの小見出し（必ず `### 【企業名またはサービス名】見出しタイトル` の形式で h3 小見出しにする）
    - 空行
    - ソースURL（そのまま記載）
    - 空行
    - 本文：専門家としての解説コラム（各300〜400文字。各ニュースの「概要」にある事実・数値・施策内容を正確に踏まえ、市場背景、フィールドマーケティングへの具体的なインパクト、現場で取るべきアクションを解説。タイトルからの憶測や無意味な一般論の水増し・装飾語は排除）。

【文体・書式ルール（厳守）】
- 文体は必ず「です・ます調（敬体）」で統一してください。「だ・である調（常体）」は一切使用禁止です。
- レポート全体は1600〜1800文字（最大でも2000文字以内）。
- 句点（。）ごとに改行し、2〜3文を1段落として段落間に空行を1つ入れてください（1文ごとに空行を入れないでください）。
- 同じ語の重複（「狙う狙いだ」等）や不自然な日本語を避け、自然で読みやすいビジネスコラム調に推敲してください。
- リンクはURLをそのまま記載してください。
"""
    return _generate_report_with_style_guard(prompt)


# ---------------------------------------------------------------------------
# 週間まとめ（日曜）
# ---------------------------------------------------------------------------
def generate_weekly_summary(now_jst):
    print("過去1週間のレポートをまとめています...")
    reports = []
    for i in range(1, 8):
        d = (now_jst - datetime.timedelta(days=i)).strftime("%Y-%m-%d")
        path = os.path.join(config.REPORTS_DIR, f"{d}-daily-report.md")
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                reports.append(f"--- {d} ---\n" + f.read())
    if not reports:
        print("過去のレポートが見つからないため、まとめを作成できません。")
        return None

    context = "\n\n".join(reports)
    prompt = f"""
あなたはフィールドマーケティングの専門家です。過去1週間に作成した以下の記事まとめを参照し、
一般消費者や現場実務者を対象として、暮らしや売場の身近な部分に影響が出そうな動きを整理・共有する週間まとめ記事を作成してください。
店舗の新規出店・オープンに関する話題は取り上げないでください。

【過去1週間の記事内容】
{context}

【アウトプット構成ルール】
- `article_title`: 【週間まとめ】暮らしを変えるリテール最新トレンド（{now_jst.strftime('%m/%d')}週）
- `target_entities`: 今週の注目トピックとして本文で重点的に取り上げた具体的な企業名・サービス名のみの配列（1要素につき1社・1サービス、最大6件。一般名詞は含めない）
- `daily_report`: 記事本文（※記事タイトルは本文冒頭に含めず、全体俯瞰から書き始めてください）

【本文（daily_report）の構成】
1. 全体俯瞰（導入文）
2. 注目トピックの深掘り（3〜4つ。各トピックのタイトルは必ず `### ` から始まるh3小見出し）
3. まとめ

【文体・書式ルール（厳守）】
- 文体は必ず「です・ます調（敬体）」で統一してください。「だ・である調（常体）」は一切使用禁止です。
- 文字数：2000文字程度
- 句点（。）ごとに改行し、2〜3文を1段落として段落間に空行を1つ入れてください（1文ごとに空行を入れないでください）。
- 同じ語の重複や不自然な日本語を避け、自然で読みやすい文章に推敲してください。
"""
    return _generate_report_with_style_guard(prompt)


# ---------------------------------------------------------------------------
# noteハッシュタグ
# ---------------------------------------------------------------------------
_PROTECTED_MIDDOT_NAMES = [
    "セブン‐イレブン・ジャパン",
    "セブン-イレブン・ジャパン",
    "セブン・イレブン・ジャパン",
    "ドン・キホーテ",
    "セブン・イレブン",
    "セブン‐イレブン",
    "ロビン・フッド",
    "V・ドラッグ",
    "セキミキ・グループ",
    "ザ・ビッグ",
    "ミスター・マックス",
]
_HEADING_IGNORE_WORDS = ("日刊", "週間まとめ", "テスト")


def _entity_alias_key(text):
    """法人格・HD表記ゆれ（例: 株式会社ファミリーマート と ファミリーマート、クリエイトSD と クリエイトSDHD）を同一視するキー"""
    key = config.normalize_key(text)
    for prefix in ("株式会社", "株"):
        if key.startswith(prefix) and len(key) > len(prefix):
            key = key[len(prefix):]
    for suffix in ("ホールディングス", "HOLDINGS", "HD", "ジャパン", "JAPAN", "株式会社", "株"):
        if key.endswith(suffix) and len(key) > len(suffix):
            key = key[:-len(suffix)]
    return key


def _clean_entity_name(name):
    c = (name or "").strip()
    c = re.sub(r"^(?:株式会社|（株）|\(株\))\s*", "", c)
    c = re.sub(r"\s*(?:株式会社|（株）|\(株\))$", "", c)
    c = re.sub(r"・ジャパン$", "", c)
    # noteのハッシュタグで区切り扱いされる記号・ハイフン類を除去
    c = re.sub(r"[#＃!！?？,，.。:：;；\[\]【】\-‐‑‒–—―－]", "", c)
    return c.strip()


def _split_entity_text(raw):
    """中黒を含む固有名詞（ドン・キホーテ等）を保護しつつ、区切り記号で企業名を個別分割する"""
    text = (raw or "").strip()
    if not text:
        return []

    placeholders = {}
    protected = text
    for idx, name in enumerate(_PROTECTED_MIDDOT_NAMES):
        if name in protected:
            token = f"__MIDDOT_{idx}__"
            protected = protected.replace(name, token)
            placeholders[token] = name

    parts = re.split(r"[/／、・,，&＆]+", protected)
    restored = []
    for p in parts:
        for tok, orig in placeholders.items():
            p = p.replace(tok, orig)
        cleaned = _clean_entity_name(p)
        if cleaned and len(cleaned) <= 20:
            restored.append(cleaned)
    return restored


def build_note_tags(article_title, body_text="", target_entities=None):
    """
    note用ハッシュタグ（上限 NOTE_TAG_LIMIT 個 = 7個、下限なし）を生成する。
    1. 「フィールドマーケティング」（最優先・固定必須）
    2. target_entities（構造化出力された対象企業名・サービス名）を第一優先で採用
    3. タイトルの【】および（空の場合のみ）本文の ### 【】 から不足分を補完
    """
    must_tags = [t for t in config.NOTE_MUST_TAGS if t]
    seen_norm = {_entity_alias_key(t) for t in must_tags}
    entities = []

    def _add_entity(raw_name):
        for item in _split_entity_text(raw_name):
            if any(k in item for k in _HEADING_IGNORE_WORDS):
                continue
            key = _entity_alias_key(item)
            if key and key not in seen_norm:
                seen_norm.add(key)
                entities.append(item)

    # 1. Gemini が構造化出力した target_entities を最優先で採用
    if isinstance(target_entities, list):
        for item in target_entities:
            if isinstance(item, str):
                _add_entity(item)
    elif isinstance(target_entities, str):
        _add_entity(target_entities)

    # 2. タイトルの【】から補完（重複は _entity_alias_key で自動除外）
    title_m = re.search(r"【(.*?)】", article_title or "")
    if title_m and not any(k in title_m.group(1) for k in _HEADING_IGNORE_WORDS):
        _add_entity(title_m.group(1))

    # 3. 万一両方から取れなかった場合のみ、本文の ### 【...】 小見出しから補完
    if not entities and body_text:
        for bm in re.finditer(r"^###\s+【(.*?)】", body_text, re.MULTILINE):
            if not any(k in bm.group(1) for k in _HEADING_IGNORE_WORDS):
                _add_entity(bm.group(1))

    return (must_tags + entities)[:config.NOTE_TAG_LIMIT]


# ---------------------------------------------------------------------------
# X投稿案
# ---------------------------------------------------------------------------
def _resolve_mapped_article_path(raw_name):
    """retail_url_mapping.md 内のファイル名を reports / published / posts 配下から解決する"""
    rel = (raw_name or "").replace("`", "").strip()
    if not rel:
        return None
    base = os.path.basename(rel)
    candidates = [
        os.path.join(config.REPORTS_DIR, base),
        os.path.join(config.PUBLISHED_DIR, base),
        os.path.join(config.POSTS_DIR, rel),
    ]
    for c in candidates:
        if os.path.isfile(c):
            return c
    return None


def _load_note_articles():
    articles = []
    if not os.path.exists(config.MAPPING_PATH):
        return articles
    try:
        with open(config.MAPPING_PATH, "r", encoding="utf-8") as f:
            for line in f:
                if not (line.startswith("|") and "note.com" in line):
                    continue
                parts = [p.strip() for p in line.split("|")]
                if len(parts) < 4:
                    continue
                url = parts[3]
                path = _resolve_mapped_article_path(parts[1])
                if url.startswith("https://note.com") and path:
                    articles.append({"file": path, "url": url})
    except Exception as e:
        print(f"retail_url_mapping.md の読み込みに失敗しました: {e}")
    return articles


def _article_date(article):
    m = re.match(r"^(\d{4}-\d{2}-\d{2})", os.path.basename(article["file"]))
    if m:
        try:
            return datetime.datetime.strptime(m.group(1), "%Y-%m-%d").date()
        except ValueError:
            pass
    try:
        return datetime.datetime.fromtimestamp(os.path.getmtime(article["file"]), config.JST).date()
    except Exception:
        return datetime.date(2000, 1, 1)


def generate_x_posts(today_report, today_url=""):
    print("X（Twitter）用の投稿案を生成しています...")
    note_articles = [a for a in _load_note_articles() if a["url"] != today_url]
    today = datetime.datetime.now(config.JST).date()
    recent = [a for a in note_articles if today - datetime.timedelta(days=14) <= _article_date(a) < today]
    pool = recent if len(recent) >= 2 else note_articles
    selected = random.sample(pool, 2) if len(pool) >= 2 else pool

    past = []
    for a in selected:
        m = re.match(r"^(\d{4}-\d{2}-\d{2})", os.path.basename(a["file"]))
        with open(a["file"], "r", encoding="utf-8") as f:
            past.append(f"【過去のnote記事: {m.group(1) if m else '過去記事'}】\nURL: {a['url']}\n" + f.read()[:2000])

    url_text = today_url or "[本日のnoteのURL]"
    prompt = f"""
あなたはリテールDXとフィールドマーケティングの専門家です。
本日のレポートと過去の記事を元に、X（Twitter）で1日に3回投稿するためのポスト案を作成してください。

【本日のレポート】
{today_report}

【過去のnote記事（再紹介用）】
{chr(10).join(past)}

【アウトプット要件】
1. 「本日の新着記事」に関するポスト
2. 「過去記事1」に関するポスト
3. 「過去記事2」に関するポスト

・ブログ（note）記事を読みたくなるティーザーにしてください。
・「本日の新着記事」のポストの最後には、必ず {url_text} をそのまま記載してください。
・「過去記事」のポストの最後には、それぞれの「URL」の値をそのまま記載してください。
・本文＋ハッシュタグ2つ＋URLで全角140文字に収まるよう、本文は必ず110文字以内にしてください。
・専門家としての鋭い視点や、現場の人が「なるほど」と思う気づきを含めること。
・プレーンテキストで、以下のフォーマットで出力してください。

【本日のX投稿案】

① 本日の新着記事（昼・公開直後）
(ポスト本文)
(今日のURL)

② 過去記事ピックアップ（夕方・夜）
(ポスト本文)
(過去記事1のURL)

③ 過去記事ピックアップ（翌朝・通勤時間帯）
(ポスト本文)
(過去記事2のURL)
"""
    try:
        return _generate(prompt, task="x_post").text.strip()
    except Exception as e:
        print(f"X投稿案の生成に失敗しました: {e}")
        return ""
