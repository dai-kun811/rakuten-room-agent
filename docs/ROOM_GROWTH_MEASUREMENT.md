# ROOM・X 改善計測の運用ルール

## 結論

ROOMとXの公開物を共通IDで記録し、24時間・72時間・7日後の反応と楽天公式成果を別々の一次証跡として保存する。取得できない値は0にせず `UNMEASURED`、商品URLが一致する注文も「関連あり・因果未証明」とする。

この機能はローカル証跡の取込と集計だけを行う。ROOM/Xへの投稿、フォロー、いいね、Windowsタスク変更、外部API接続は行わない。

## 改善1: 公開事故の防止

- Xの書込経路は公式APIの1系統だけにする。
- X本体の予約投稿が0件であることを確認した日時を、ローカルの `publication-control.json` に記録する。
- インシデント未解決、確認から24時間超過、許可外の商品タイプ、ROOM投稿証跡不一致のいずれかで停止する。
- 投稿制御のひな型は `config/room-x-publication-control.example.json`、固定方針は `config/room-x-publication-policy.json`。
- 本番制御ファイルの作成、タスク再開、外部公開は別途の本番承認対象。

## 改善2: 投稿単位の統合計測

保存先は `.local/room-worker/growth-metrics/`。Git管理しない。

- ROOM: `room-...` ID。manifest候補と `post-ledger.jsonl` の同日・同枠 `posted` が一致した場合だけ登録する。
- X: `x-...` ID。成功receiptと不変plan/releaseを結合する。今後の公式API投稿はreceipt作成時に自動登録する。
- 反応: 公開後24/72/168時間のスナップショットを別ファイルで固定する。
- 収益: 楽天公式の期間差分だけを取り込み、重複注文を拒否する。

既存X証跡の取込:

```powershell
.venv\Scripts\python.exe src\room_growth_metrics.py sync-x `
  --state-root .local\room-worker\x-publisher
```

ROOM投稿証跡の取込:

```powershell
.venv\Scripts\python.exe src\room_growth_metrics.py sync-room `
  --post-ledger .local\room-worker\post-ledger.jsonl `
  --database .local\room-worker\operations.db
```

`operations.db` の最新manifestを使用する。監査時は既存運用と同様、投稿worker停止とWAL/SHM不在を確認した安定コピーを入力にする。artifactから照合する場合だけ `--manifest` で明示できる。

観測値の例。未取得項目は省略しても保存時に `UNMEASURED` になる。

```json
{
  "version": 1,
  "content_id": "x-0123456789abcdefabcd",
  "source": "x_public",
  "window_hours": 24,
  "observed_at": "2026-12-03T09:00:00+09:00",
  "metrics": {"impressions": 120, "engagements": 12, "link_clicks": 3}
}
```

## 改善3: 商品と本文の多様化

- 1日3枠は可能な限り商品タイプを重複させない。
- 直近7日で同じ商品タイプが4回以上なら、代替候補を優先する。
- 公式成果でURL一致が確認できた外出支援は、7日頻度と最終投稿日が同条件のときだけソフト優先する。売れ筋への固定や品質基準の緩和には使わない。
- 3枠は「実績仮説・隣接課題・探索」を混ぜる。育児用品だけに狭めず、家事、外出、季節、ギフトなど同じ購入者の場面を広げる。
- これはソフト上限とし、候補不足時は上限を緩和して品質合格3枠を優先する。
- 既存のURL重複、本文類似、タイトル一致、短縮名、品質ゲートは緩和しない。
- Xの2〜5歳プロフィールと適合しない新生児中心商品は、ROOM投稿済みでもX宣伝対象にしない。

## 改善4: Xは一度に1要因だけ検証

検証可能な要因は `hook`、`visual`、`time`、`question` の4つ。一つの実験で変更できるのは一つだけとし、対照/変更の各群2件以上、かつ共通する2週以上で同方向の差が再現した場合だけ `replicated_lift_candidate` とする。

候補になっても自動で標準化しない。X再開後、プロフィール、テーマ、投稿形式など他条件を固定できる期間に登録する。

```powershell
.venv\Scripts\python.exe src\room_growth_metrics.py register-experiment --input .local\experiment.json
.venv\Scripts\python.exe src\room_growth_metrics.py evaluate-experiment --experiment-id hook-test-01
```

## 改善5: 月次の収益判断

楽天公式のクリック、注文、売上、未確定報酬、確定報酬を `period_delta` で取り込む。同一商品URLのROOM投稿があっても、時間順とURL一致だけで売上原因とは断定しない。

```powershell
.venv\Scripts\python.exe src\room_growth_metrics.py import-affiliate --input .local\affiliate-delta.json
.venv\Scripts\python.exe src\room_growth_metrics.py monthly-report --month 2026-12
```

確定注文日の証拠が複数期間にない月は `insufficient_confirmed_periods` とする。十分な期間があっても出力は再検討可能状態にするだけで、戦略を自動変更しない。

### X試用の費用・利益判定

X公式請求の期間差分は、楽天成果やX反応へ混ぜず、別の費用証跡として取り込む。
円換算は推測せず、請求画面・カード明細等で確認できた円額だけを`api_cost_yen`へ入れる。
取得できない場合は省略し、`UNMEASURED`のままにする。

```json
{
  "version": 1,
  "mode": "period_delta",
  "period_start": "2026-11-13",
  "period_end": "2026-11-19",
  "metrics": {"api_cost_yen": 450, "api_cost_usd_cents": 300}
}
```

```powershell
.venv\Scripts\python.exe src\room_growth_metrics.py import-x-cost --input .local\x-cost-delta.json
.venv\Scripts\python.exe src\room_growth_metrics.py trial-report --start 2026-11-13 --end 2026-12-10
```

`trial-report`は、Xの24/72/168時間反応、楽天公式クリック・注文・確定報酬、X API費用、
差引利益を4区分で出す。全期間の楽天成果と費用が揃わなければ利益は`UNMEASURED`。
確定報酬がAPI費用の3倍以上かつ差引1,000円以上で、測定済み期間が2期間以上ある場合だけ
`owner_review_eligible`とする。ただし商品URLや時刻の一致はX起因の証明ではないため、
自動再開は常に行わず、社長確認を必須とする。

過去にヒップシートが `wipes` と記録された例があるため、週次・月次の注文集計では実際の商品名を優先して購入ニーズを再分類する。ヒップシート、抱っこ紐、ベビーキャリア、スリング、ベビーカーバッグは `outing_support` として集計する。これは分析上の補正であり、専用の安全な固定文がない抱っこ用品を自動投稿対象へ戻すものではない。

## 定期レビュー

```powershell
.venv\Scripts\python.exe src\room_growth_metrics.py weekly-report --week-start 2026-11-30
```

週次出力は投稿数、ROOM商品タイプ構成、期限到来済みで未取得の観測、実験判定に加え、期間が完全に揃った楽天公式クリック・注文・売上・報酬、URL一致注文の商品タイプと購入ニーズを示す。期間が欠ける公式値は0にせず `UNMEASURED`。数値不足時は推測で勝ちパターンを作らず、次に取得すべき証拠を残す。

同ジャンル上位10名の公開比較と今回の反映根拠は `docs/ROOM_PEER_REVENUE_RESEARCH_2026-12-13.md` を参照する。
