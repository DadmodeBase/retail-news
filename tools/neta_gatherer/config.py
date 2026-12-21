"""
config.py
neta_gatherer 全体で使う設定値・定数・共通正規化ヘルパーを一元管理するモジュール。
挙動を変えたいときは基本的にこのファイルだけを編集すればよい。
"""

import datetime
import os
import re
import unicodedata
from dotenv import load_dotenv

# ---------------------------------------------------------------------------
# パス・環境変数
# ---------------------------------------------------------------------------
JST = datetime.timezone(datetime.timedelta(hours=9))
PROJECT_ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def find_file(filename, subdirs=("config", "")):
    """PROJECT_ROOT 配下の複数ディレクトリからファイルを探す"""
    for sub in subdirs:
        path = os.path.join(PROJECT_ROOT, sub, filename)
        if os.path.exists(path):
            return path
    return os.path.join(PROJECT_ROOT, filename)


def normalize_key(text):
    """タグ・企業名比較用の正規化（#・記号・全半角・大小文字の揺れを吸収）"""
    t = unicodedata.normalize("NFKC", text or "").lstrip("#").upper()
    return re.sub(r"[\W_]", "", t)


_env_path = find_file(".env")
if os.path.exists(_env_path):
    load_dotenv(dotenv_path=_env_path)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
EMAIL_SENDER = os.getenv("EMAIL_SENDER")
EMAIL_PASSWORD = os.getenv("EMAIL_PASSWORD")
EMAIL_RECEIVER = os.getenv("EMAIL_RECEIVER")
DRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID")
IS_GITHUB_ACTIONS = bool(os.getenv("GITHUB_ACTIONS"))
GITHUB_EVENT_NAME = os.getenv("GITHUB_EVENT_NAME", "")
FORCE_RUN = os.getenv("FORCE_RUN", "").strip().lower() == "true"

# GitHub Actions の schedule（バックアップcron）が大幅遅延して深夜・翌早朝に暴発するのを防ぐ許可時間帯（JST）
# ※ GAS からの workflow_dispatch やローカル手動実行には適用しない
SCHEDULE_ALLOWED_HOURS_JST = (9, 19)  # 09:00 以上 19:00 未満のみ許可

REPORTS_DIR = os.path.join(PROJECT_ROOT, "content", "reports")
POSTS_DIR = os.path.join(PROJECT_ROOT, "content", "posts")
MAPPING_PATH = os.path.join(PROJECT_ROOT, "content", "docs", "retail_url_mapping.md")
PUBLISHED_DIR = os.path.join(POSTS_DIR, "published")
HEADERS_DIR = os.path.join(PROJECT_ROOT, "assets", "headers")
LOGS_DIR = os.path.join(PROJECT_ROOT, "logs")
HISTORY_FILENAME = "processed_history.json"

# ---------------------------------------------------------------------------
# Gemini
# ---------------------------------------------------------------------------
# モデル優先順（無料枠対象・公式リリースが新しい順）
GEMINI_MODELS = [
    "gemini-helium",             # メイン（2026/12/18）
    "gemini-4-hydrogen",         # サブ1（2026/11/12）
    "gemini-3.8-flash",          # サブ2（2026/09/02）
    "gemini-3.7-flash",          # サブ3（2026/08/13）
    "gemini-3.6-flash",          # サブ4（2026/07/21）
    "gemini-3.5-flash-lite",     # サブ5（2026/07/21）
    "gemini-3.5-flash",          # サブ6（2026/05/19）
    "gemini-3.1-flash-lite",     # サブ7（2026/05/07）
    "gemini-3-flash-preview",    # サブ8（2025/12/17）
    "gemini-flash-latest",       # サブ9：常に最新安定版を指す公式エイリアス
    "gemini-flash-lite-latest",  # サブ10：軽量版公式エイリアス
]
GEMINI_HTTP_TIMEOUT_MS = 35000

# モデル別のタイムアウト（ミリ秒）とタスク別思考レベル
# ※ thinking_level 指定に対応する上位モデルのみ明示。未指定モデルはデフォルト値を使用。
GEMINI_MODEL_OPTIONS = {
    "gemini-helium": {
        "timeout_ms": 120000,
        "report_thinking_level": "HIGH",
        "x_post_thinking_level": "LOW",
    },
    "gemini-4-hydrogen": {
        "timeout_ms": 120000,
        "report_thinking_level": "HIGH",
        "x_post_thinking_level": "LOW",
    },
    "gemini-3.8-flash": {"timeout_ms": 45000},
    "gemini-3.7-flash": {"timeout_ms": 45000},
    "gemini-3.6-flash": {"timeout_ms": 45000},
    "gemini-3.5-flash": {"timeout_ms": 45000},
}

# ---------------------------------------------------------------------------
# note
# ---------------------------------------------------------------------------
NOTE_USER = "cool_hyena6987"
NOTE_RSS_URL = f"https://note.com/{NOTE_USER}/rss"
NOTE_COOKIE_PATH = os.path.join(PROJECT_ROOT, "config", "note_cookies.json")

# 追加先マガジン（名前は画面上の照合用、キーは公開後の検証用）
NOTE_MAGAZINE_NAME = "日刊リテールニュース & 流通トレンド分析"
NOTE_MAGAZINE_KEY = "mc924a8f6067c"

# ハッシュタグ設定（上限7個、下限なし）
#   1. 「フィールドマーケティング」（最優先・必須）
#   2. 記事の対象となる企業名・サービス名のみ（無理な穴埋めはしない）
NOTE_TAG_LIMIT = 7
NOTE_MUST_TAGS = ["フィールドマーケティング"]

# ---------------------------------------------------------------------------
# ニュースソース
# ---------------------------------------------------------------------------
FEED_RYUTSUU = "https://www.ryutsuu.biz/feed"
FEED_DIAMOND = "https://diamond-rm.net/feed/"
FEED_LNEWS = "https://lnews.jp/feed"
FEED_PRTIMES = "https://prtimes.jp/index.rdf"

ALL_FALLBACK_FEEDS = [FEED_RYUTSUU, FEED_DIAMOND, FEED_LNEWS, FEED_PRTIMES]

# 曜日別ソース設定（0=月 ... 5=土。日曜は週間まとめ）
#   (フィード一覧, 対象日数)
FEEDS_BY_WEEKDAY = {
    0: ([FEED_LNEWS, FEED_DIAMOND, FEED_RYUTSUU], 3),   # 月曜は週末分も含める
    1: ([FEED_RYUTSUU, FEED_DIAMOND, FEED_LNEWS, FEED_PRTIMES], 1),
    2: ([FEED_RYUTSUU, FEED_LNEWS, FEED_DIAMOND], 1),
    3: ([FEED_RYUTSUU, FEED_LNEWS, FEED_DIAMOND], 1),
    4: ([FEED_LNEWS, FEED_DIAMOND, FEED_RYUTSUU], 1),
    5: ([FEED_RYUTSUU, FEED_DIAMOND, FEED_LNEWS, FEED_PRTIMES], 1),
}
MAX_ARTICLES_PER_FEED = 10

# PR TIMES のみ、以下のキーワードを含む記事に絞り込む
PRTIMES_KEYWORDS = [
    "リテール", "小売", "店舗", "流通", "EC", "コンビニ", "スーパー",
    "ドラッグストア", "DgS", "薬局", "調剤", "調剤併設", "セルフメディケーション", "電子処方箋",
    "ウエルシア", "ウエルシア薬局", "イオンハピコム",
    "ツルハ", "ツルハドラッグ", "くすりの福太郎", "レデイ薬局", "杏林堂", "B&D",
    "マツキヨ", "マツモトキヨシ", "ココカラファイン", "ココカラ",
    "コスモス", "ディスカウントドラッグコスモス", "コスモス薬品",
    "サンドラッグ", "ダイレックス",
    "スギ薬局", "スギホールディングス", "スギドラッグ", "ジャパン",
    "クスリのアオキ",
    "カワチ薬品", "カワチ",
    "クリエイトSD", "クリエイト",
    "薬王堂",
    "ゲンキー", "GENKY",
    "V・ドラッグ", "ブードラッグ", "中部薬品", "バロー",
    "キリン堂",
    "サツドラ", "サッポロドラッグストアー",
    "セキ薬品", "ドラッグストアセキ",
    "マーケティング", "DX", "OMO", "POS", "決済",
    "買い物", "販促", "棚", "売場", "売り場", "接客", "無人",
    "セルフレジ", "デジタルサイネージ", "フードロス", "食品ロス",
    "ネットスーパー", "物流", "ラストワンマイル", "配送",
]

# イベント・セミナー・PR案内等の除外キーワード（全フィード・タイトル+概要が対象）
EXCLUDE_KEYWORDS = [
    "セミナー", "ウェビナー", "WEBINAR", "オンラインセミナー", "無料セミナー",
    "開催", "参加者募集", "受講生", "受講者", "登壇", "カンファレンス", "フォーラム",
    "説明会", "内覧会", "展示会", "出展", "マルシェ", "ワークショップ",
    "体験イベント", "フェス", "フェスティバル", "相談会", "交流会", "シンポジウム",
    "【PR】", "［PR］", "[PR]", "プレゼントキャンペーン", "トークショー",
    "受講募集", "出展社募集", "記念イベント", "記念セミナー",
]

# 除外するURLパス（全フィード対象：イベント案内および各媒体の新店・店舗オープンカテゴリを一元管理）
EXCLUDE_URL_PATTERNS = [
    "/seminar/",
    "/event/",
    "/webinar/",
    "/newopen/",
    "ryutsuu.biz/store/",
    "diamond-rm.net/store/",
]

# ---------------------------------------------------------------------------
# 新規出店・オープン記事の除外（タイトル判定）
#   旗艦店・新業態も含め、店舗の開店系ニュースは一律で除外する。
# ---------------------------------------------------------------------------
STORE_OPENING_WORDS = [
    "オープン", "OPEN", "開店", "出店", "新店", "号店", "開業",
    "グランドオープン", "リニューアルオープン", "プレオープン",
]
STORE_OPENING_IGNORE = [
    "オープンイノベーション", "オープンAPI", "オープンソース", "オープンデータ",
    "オープン化", "オープンプラットフォーム", "オープンハウス", "オープンポジション",
    "OPENAI", "オープンAI", "OPEN API", "OPENSOURCE",
]
STORE_CONTEXT_WORDS = [
    "店", "ストア", "ショップ", "SC", "ショッピングセンター", "モール",
    "薬局", "売場", "売り場", "大型店", "大店",
]
STORE_CONTEXT_OPENING_WORDS = ["新設", "開設", "届出", "届け出", "移転"]
