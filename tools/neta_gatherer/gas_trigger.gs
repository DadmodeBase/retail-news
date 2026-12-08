/**
 * gas_trigger.gs
 * 日刊リテールニュース（GitHub Actions: daily_report.yml）を毎日お昼前に定刻起動する Google Apps Script。
 *
 * 【初期セットアップ手順（約3分）】
 * 1. GitHub で Fine-grained Personal Access Token を発行する
 *    - GitHub 右上アイコン > Settings > Developer settings > Personal access tokens > Fine-grained tokens
 *    - Repository access: "Only select repositories" -> 「DadmodeBase/retail-news」を選択
 *    - Repository permissions > Actions: 「Read and write」に設定（他は権限不要）
 *    - 生成されたトークン（github_pat_...）をコピー
 *
 * 2. Google Apps Script (https://script.google.com/) で新規プロジェクトを作成し、このコードを貼り付けて保存
 *
 * 3. 左メニュー「プロジェクトの設定（歯車アイコン）」一番下の「スクリプト プロパティ」に以下を追加
 *    - プロパティ: GITHUB_TOKEN
 *    - 値: 手順1でコピーしたトークン
 *
 * 4. エディタ上部の関数選択プルダウンで「setupDailyTrigger」を選んで「実行」をクリック（初回のみ権限承認）
 *    -> 毎日 11:50 JST 頃（お昼 12:00 前後着地）の定刻トリガーが自動登録されます。
 *    -> 動作確認したい場合は「triggerDailyReport」を選んで「実行」すると即座に GitHub Actions が起動します。
 */

const GITHUB_CONFIG = {
  owner: 'DadmodeBase',
  repo: 'retail-news',
  workflowFile: 'daily_report.yml',
  ref: 'main',
  targetHourJst: 11,
  targetMinuteJst: 50, // 11:50 JST 頃に起動 -> 約2〜3分で 12:00 前後に note 公開着地
};

/**
 * GitHub Actions の workflow_dispatch を呼び出して日刊レポート生成を起動する
 */
function triggerDailyReport() {
  const token = PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN');
  if (!token) {
    throw new Error('スクリプト プロパティに GITHUB_TOKEN が設定されていません。');
  }

  const url =
    `https://api.github.com/repos/${GITHUB_CONFIG.owner}/${GITHUB_CONFIG.repo}` +
    `/actions/workflows/${GITHUB_CONFIG.workflowFile}/dispatches`;

  const response = UrlFetchApp.fetch(url, {
    method: 'post',
    contentType: 'application/json',
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28',
    },
    payload: JSON.stringify({ ref: GITHUB_CONFIG.ref }),
    muteHttpExceptions: true,
  });

  const status = response.getResponseCode();
  if (status === 204) {
    console.log(`[OK] workflow_dispatch を正常に送信しました (${new Date().toLocaleString('ja-JP', { timeZone: 'Asia/Tokyo' })} JST)`);
  } else {
    const body = response.getContentText();
    throw new Error(`[エラー] GitHub API 呼び出し失敗 (HTTP ${status}): ${body}`);
  }
}

/**
 * 毎日定刻（JST 11:50頃）の時間主導型トリガーを登録する（初回1回だけ実行）
 * ※ 既存の triggerDailyReport トリガーがあれば削除してから作り直すため、何度実行しても重複しません。
 */
function setupDailyTrigger() {
  const triggers = ScriptApp.getProjectTriggers();
  for (const t of triggers) {
    if (t.getHandlerFunction() === 'triggerDailyReport') {
      ScriptApp.deleteTrigger(t);
      console.log('既存の triggerDailyReport トリガーを削除しました。');
    }
  }

  ScriptApp.newTrigger('triggerDailyReport')
    .timeBased()
    .inTimezone('Asia/Tokyo')
    .everyDays(1)
    .atHour(GITHUB_CONFIG.targetHourJst)
    .nearMinute(GITHUB_CONFIG.targetMinuteJst)
    .create();

  console.log(
    `[OK] 毎日 ${GITHUB_CONFIG.targetHourJst}:${String(GITHUB_CONFIG.targetMinuteJst).padStart(2, '0')} JST 頃` +
    ' に triggerDailyReport を実行する定刻トリガーを登録しました。'
  );
}
