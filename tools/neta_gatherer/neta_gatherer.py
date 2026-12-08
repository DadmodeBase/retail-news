"""
neta_gatherer.py
日刊リテールニュース自動配信システム メインエントリポイント

全体の流れ:
  1. 時間帯ガード（GitHub schedule イベントの深夜・翌早朝暴発をブロック）
  2. 重複実行ガード（当日レポートが既に保存または note 公開済みなら即スキップ）
  3. note RSS から未登録の手動公開記事を確認（コミットは後段で統合）
  4. RSSフィードからニュース収集（URL・新規出店・イベント等はコード側で除外）
  5. Gemini でレポート本文・記事タイトル・対象企業リストを構造化生成
  6. note へ自動投稿（タグ設定・マガジン追加・公開後API検証・自動修復）
  7. レポートと URL マッピングをまとめて1回だけ Git コミット＆プッシュ
  8. X（Twitter）投稿案の生成 & メール送信（未投稿時は件名でアラート通知）
"""

import datetime
import os
import socket
import sys
sys.dont_write_bytecode = True
import traceback

socket.setdefaulttimeout(30)
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", line_buffering=True)

import config
import content_generator
import news_fetcher
import note_publisher
import storage


def validate_environment():
    """必要な環境変数が設定されているか確認"""
    required = {
        "GEMINI_API_KEY": config.GEMINI_API_KEY,
        "EMAIL_SENDER": config.EMAIL_SENDER,
        "EMAIL_PASSWORD": config.EMAIL_PASSWORD,
        "EMAIL_RECEIVER": config.EMAIL_RECEIVER,
    }
    missing = [k for k, v in required.items() if not v]
    if missing:
        print(f"[警告] 以下の環境変数が設定されていません: {', '.join(missing)}")
    else:
        print("[OK] 基本的な環境変数の設定を確認しました。")


def _is_schedule_out_of_window(now_jst):
    """GitHub Actions の schedule トリガーが深夜・早朝に遅延発火したかを判定"""
    if not (config.IS_GITHUB_ACTIONS and config.GITHUB_EVENT_NAME == "schedule"):
        return False
    start_h, end_h = config.SCHEDULE_ALLOWED_HOURS_JST
    return not (start_h <= now_jst.hour < end_h)


def main():
    try:
        validate_environment()

        now_jst = datetime.datetime.now(config.JST)
        date_str = now_jst.strftime("%Y-%m-%d")
        weekday = now_jst.weekday()  # 0=Mon ... 6=Sun

        # 1. 時間帯ガード（バックアップ schedule の日跨ぎ早朝暴発防止）
        if _is_schedule_out_of_window(now_jst):
            start_h, end_h = config.SCHEDULE_ALLOWED_HOURS_JST
            print(
                f"[スキップ] schedule イベントが許可時間帯（JST {start_h:02d}:00〜{end_h:02d}:00）外に"
                f"遅延発火したため終了します（現在時刻: {now_jst.strftime('%Y-%m-%d %H:%M:%S')} JST）。"
            )
            return

        # 2. 重複実行ガード（最優先：スキップ時は無駄なRSS同期やコミットを一切走らせない）
        report_filename = f"{date_str}-daily-report.md"
        md_report_path = os.path.join(config.REPORTS_DIR, report_filename)
        if config.IS_GITHUB_ACTIONS and not config.FORCE_RUN:
            storage.git_pull()
            if os.path.exists(md_report_path):
                print(f"[スキップ] 本日分（{date_str}）のレポートは既に生成・保存済みです。")
                return

            published_note = note_publisher.check_today_published_on_note(date_str)
            if published_note:
                print(f"[スキップ] noteに本日分（{date_str}）の記事が既に公開されています: {published_note.get('url')}")
                return
        elif config.IS_GITHUB_ACTIONS and config.FORCE_RUN:
            print("[強制実行] force_run が指定されたため、重複実行ガードをスキップして新規生成・投稿を実行します。")
            storage.git_pull()

        # 3. note未登録記事の同期（変更パスだけ保持し、後でレポートと一緒に1回でコミットする）
        synced_paths = storage.sync_note_articles()

        # 4. Google Driveから過去記事タイトルの履歴を取得（重複ピックアップ防止）
        service = storage.get_drive_service() if config.DRIVE_FOLDER_ID else None
        history, file_id = storage.load_history(service) if service else ([], None)

        # 5. レポート生成
        if weekday == 6:
            outputs = content_generator.generate_weekly_summary(now_jst)
        else:
            feeds, target_days = config.FEEDS_BY_WEEKDAY.get(weekday, (config.ALL_FALLBACK_FEEDS, 1))
            fetched_articles = news_fetcher.fetch_latest_news(
                feeds=feeds,
                target_days=target_days,
                history=history,
                now_jst=now_jst,
            )
            if not fetched_articles:
                print("対象となる新しい記事がないため終了します。")
                return

            outputs = content_generator.generate_daily_report(fetched_articles)

            if service and history is not None:
                new_titles = [a["title"] for a in fetched_articles]
                history.extend(new_titles)
                storage.save_history(service, history, file_id)

        if not outputs:
            print("[エラー] レポートの生成に失敗しました。")
            return

        article_title = outputs.get("article_title", f"【日刊】リテール最新トレンド - {date_str}")
        daily_report = outputs.get("daily_report", "")

        # 6. レポート保存 & ヘッダー画像の解決（一時コピーなし）
        os.makedirs(config.REPORTS_DIR, exist_ok=True)
        with open(md_report_path, "w", encoding="utf-8") as f:
            f.write(daily_report)

        header_path = storage.resolve_header_image(date_str)
        attachments = [md_report_path]
        if header_path:
            attachments.append((header_path, f"{date_str}-header.png"))

        # 7. note への自動投稿
        note_url = ""
        note_error_msg = ""
        cookie_configured = note_publisher.has_cookie_config()
        tags = content_generator.build_note_tags(
            article_title,
            daily_report,
            target_entities=outputs.get("target_entities"),
        )
        print(f"設定対象ハッシュタグ: {tags}")
        print(f"設定対象マガジン: {config.NOTE_MAGAZINE_NAME}")

        if cookie_configured:
            try:
                pub_result = note_publisher.publish_with_verification(
                    title=article_title,
                    body_text=daily_report,
                    header_image_path=header_path,
                    tags=tags,
                    magazine_name=config.NOTE_MAGAZINE_NAME,
                    magazine_key=config.NOTE_MAGAZINE_KEY,
                    headless=True,
                )
                if pub_result.get("success"):
                    note_url = pub_result.get("url", "")
                    print(f"[OK] noteへの自動投稿が完了しました: {note_url}")
                else:
                    note_error_msg = pub_result.get("message") or "原因不明の投稿失敗"
                    print(f"[注意] note自動投稿に失敗しました: {note_error_msg}")
            except Exception as e:
                note_error_msg = str(e)
                print(f"[注意] note自動投稿処理で例外が発生しました（後続処理は継続します）: {e}")
                traceback.print_exc()
        else:
            print("[情報] noteのセッションCookieが未設定のため自動投稿をスキップしました。")

        # 8. URLマッピング登録 & Gitへの一括コミット（1日1コミットに統合）
        mapped_paths = []
        if note_url:
            mapped_paths = storage.register_article_mapping(report_filename, article_title, note_url)

        commit_paths = [f"content/reports/{report_filename}", *synced_paths, *mapped_paths]
        storage.git_commit_and_push(
            paths=commit_paths,
            message=f"auto: save daily report {date_str}",
        )

        # 9. X（Twitter）投稿案の生成 & メール送信
        x_posts_text = ""
        try:
            x_posts_text = content_generator.generate_x_posts(daily_report, today_url=note_url)
        except Exception as e:
            print(f"[注意] X投稿案の生成で例外が発生しました（メール送信は継続します）: {e}")

        note_failed = cookie_configured and not note_url
        subject_prefix = "【要確認：note未投稿】" if note_failed else "【日刊】"
        email_body = "本日のレポートを添付します。\n\n"
        if note_url:
            email_body += f"【公開済み note URL】\n{note_url}\n\n"
        elif note_failed:
            email_body += (
                "【警告：noteへの自動投稿が未完了です】\n"
                f"理由: {note_error_msg}\n"
                "※Cookie期限切れの場合はローカルで login_note_local.py を実行し、NOTE_SESSION_COOKIES を更新してください。\n\n"
            )
        if x_posts_text:
            email_body += x_posts_text

        try:
            storage.send_email(
                subject=f"{subject_prefix}{article_title} - {date_str}",
                body=email_body,
                attachments=attachments,
            )
        except Exception as e:
            print(f"[エラー] メール送信に失敗しました: {e}")
            traceback.print_exc()

        print("[OK] すべての工程が正常に完了しました。")

    except Exception as e:
        print(f"[致命的エラー] 処理全体で例外が発生しました: {e}")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
