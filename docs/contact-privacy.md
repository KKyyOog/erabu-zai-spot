# 連絡先の公開前手順と削除運用

## アプリでの取扱い

- 連絡先カードは任意です。本人が選んだ問い合わせ相手に共有し、相手の履歴には既定で共有から90日間表示します。本人はプロフィールから、カードと送信済みの共有コピーを一括で削除できます。
- LINE通知には問い合わせ履歴を開くリンクを載せます。投稿への問い合わせに対する短文返信は `match_replies` に保存し、当事者のみが閲覧できます。運営宛ての問い合わせ本文と返信は、送信者と管理者がアプリで確認します。通知には本文を入れず、確認画面へのリンクを載せます。運営の受付フォームが無効な環境では公式LINEのトークから送信します。公開投稿の自由記入欄や写真には連絡先を含めないよう案内します。
- 削除依頼がアプリ上の共有コピー以外にも及ぶ場合は、公式LINEで依頼を受け付けます。本人確認後、投稿・問い合わせ本文・画像・旧Sheets・エクスポート・バックアップのうち対象のコピーを調べ、保持期限と対応結果を依頼者に伝えます。過去に届いたLINE通知や相手自身が保存したコピーは、相手の手元に残る場合があります。

## 公開前の反映順序

1. ステージングで、対象DBと接続ロール、復元手順を確認します。本番の作業時間を確保し、古いWebプロセスと通知ワーカーを止めます。古いプロセスが動いていると、移行中も旧通知を書き込んだり配信したりできます。
2. DB所有者用の接続を使って `python scripts/migrate_contact_privacy.py --app-role <runtime-role>` を実行します。旧形式の通知本文が消去され、未送信の旧通知は失敗扱いになります。問い合わせ履歴は残ります。権限の設定は、実在する専用ロールを指定した場合に行います。`users`、`matching_history`、`contact_cards`、`contact_share_logs`、`notification_outbox`、`support_inquiries` への `PUBLIC` と既存の `anon`、`authenticated`、`service_role` の直接権限を取り除き、RLSを有効にしてアプリ用ロールに必要なテーブル操作を許可します。実行前に他サービスの依存、継承ロール、既存のポリシーとビュー、対象スキーマを確認してください。
3. Renderの **Environment** で `APP_ENV=production`、`LINE_LOGIN_ENABLED=true`、`SECURITY_REQUIRE_LINE_ID_TOKEN=true`、`SESSION_COOKIE_SECURE=true`、`ALLOW_INSECURE_DEV_CONFIG=false`、`LIFF_DEBUG_LOGGING=false`、`FLASK_DEBUG=false` を確認します。強い `FLASK_SECRET_KEY`、PostgreSQL接続、LINE認証・通知・公式アカウントの設定を値を表示せずに照合します。`TRUSTED_PROXY_HOPS` を実際の信頼プロキシ段数に合わせます。
4. Supabaseの **Data API・Database・Backups** で、Data APIが不要なら無効化し、利用する場合は公開スキーマとアクセス経路を確認します。Webと定期ジョブに専用の実行ロールを使用し、接続先の証明書を検証できる構成では `DATABASE_SSLMODE=verify-full` を使います。Table Editor、ログ、バックアップ、旧Sheetsを閲覧できる運用者と保存期限を確認します。バックアップを戻す場合は、公開前に削除済みデータの復元有無を確認して再削除します。旧Sheetsから再移行する場合も、削除済みデータが再登録されないよう移行対象を照合します。
5. LINE Developersで、対象LIFFのエンドポイント、`openid` と `profile`、Messaging APIチャンネルとのProvider・公式アカウント紐付け、Webhookを確認します。管理者と検証用利用者で、ヘルプからの受付、管理画面からの返信、双方のLINE通知を確認します。他の機能で使用していなければLIFFの `chat_message.write` を外します。
6. Webアプリと送信ジョブを新しいコードで起動します。`flask --app run send-notifications` を5分ごと、`flask --app run clean-upload-jobs` または `flask --app run clean-operational-data` を日次で実行します。`CONTACT_SHARE_RETENTION_DAYS` の既定値は90日、`FAILED_NOTIFICATION_RETENTION_DAYS` と `SENT_NOTIFICATION_RETENTION_DAYS` は各30日です。

本番はDB所有者用の接続で必要なテーブルと移行を先に準備し、Webと定期ジョブの `AUTO_CREATE_TABLES` を `false` に設定します。この値でも起動時に不足している運用テーブルを作る処理があるため、実行ロールでの起動と各ジョブの動作をステージングで確認してください。既定の90日を適用すると、それ以前の共有は画面から消え、日次ジョブでDB上のコピーも削除します。

## ステージングでの確認

- 架空番号 `+1 202-555-0100` と `fixture@example.invalid` を使い、別々の検証用IDでカード保存、共有確認、相手への公開、削除を順に試します。未ログイン、第三者、期限切れのセッション、CSRFなしでは閲覧・更新できないことを確認します。
- DBとLINE送信先をモックし、共有・問い合わせ・状態更新のキューとLINE本文に架空の連絡先が含まれないこと、旧通知が再送されないことを確認します。
- 期限切れの共有行をシードし、ジョブ前に相手画面から消え、ジョブ後に行が消えることを確認します。時刻と保存日数はステージングだけで調整します。
- 公開ドメインでHTTPS、`Secure`・`HttpOnly`・`SameSite`、`Cache-Control: no-store` を確認します。ロール別の確認は読取り権限だけを持つステージング接続で行い、匿名・一般ロールから連絡先行を読めないことを確認します。
