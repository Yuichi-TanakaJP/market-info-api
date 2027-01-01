# API Contract

エンドポイントの仕様は `/docs`（OpenAPI）が一次情報源。  
このドキュメントは OpenAPI では表現しにくい事項のみを補記する。

---

## 3 repo の関係

```
market_info  →（R2 publish）→  market-info-api  →（HTTP）→  mini-tools
```

- **market_info**: 日次バッチが JSON を生成し Cloudflare R2 に publish する
- **market-info-api**: R2 から取得して TTL キャッシュを挟み返す薄い API レイヤー
- **mini-tools**: この API を呼び出してチャート・テーブルを描画する

---

## 横断参照入口

API contract を変更する前に、次の docs を確認する。

| 参照先 | 確認すること |
|---|---|
| [`docs/resource-usage.md`](resource-usage.md) | cache / range / search / compact publish が Cloud Run memory、R2 reads、無料枠に与える影響 |
| [`market_info/docs/architecture.md`](https://github.com/Yuichi-TanakaJP/market_info/blob/main/docs/architecture.md) | 3 repo 全体のデータフローと関連 docs |
| [`market_info/docs/reference/policy_decision_rules.md`](https://github.com/Yuichi-TanakaJP/market_info/blob/main/docs/reference/policy_decision_rules.md) | heavy / broad-range / reusable derived data をどの層に置くかの標準ルール |
| [`market_info/docs/reference/publish_contract_inventory.md`](https://github.com/Yuichi-TanakaJP/market_info/blob/main/docs/reference/publish_contract_inventory.md) | R2 published family、object path、schema source、compact artifact 候補 |
| [`mini-tools/docs/specs/cross-cutting/market-tools-data-fetch-paths.md`](https://github.com/Yuichi-TanakaJP/mini-tools/blob/main/docs/specs/cross-cutting/market-tools-data-fetch-paths.md) | UI 側が必要とする endpoint、fallback、internal route の現在仕様 |

`market-info-api` は API contract、R2 fetch、軽い request-time composition、TTL cache、query filter、HTTP error contract を担当する。広範囲で再利用される派生データは、API process-local cache だけで抱えず、`market_info` で compact artifact として R2 publish する案を先に評価する。

---

## 共通ルール

### エラーコード

| コード | 意味 | mini-tools 側の対応 |
|--------|------|---------------------|
| 401 | Private endpoint の Bearer token がない、または不一致 | mini-tools サーバー設定を確認し、ブラウザーへ token を返さない |
| 404 | 指定日・月のデータが R2 に存在しない | ローカル fallback に切り替える |
| 422 | パスパラメータの形式不正 | リクエスト前にバリデーションする |
| 502 | R2 からの取得失敗（ネットワーク障害・認証エラー等） | ローカル fallback に切り替える |
| 503 | Private endpoint のサーバー認証または R2 設定不足 | 運用設定を修正する。公開 fallback は作らない |

### Fallback 設計

mini-tools は API が 404 / 502 / timeout を返した場合、`public/` 以下のローカル JSON に fallback する。  
API が正常時はローカル JSON を使わないこと（stale データ混入を防ぐ）。

### date パラメータの形式

`{date}` を受け付けるエンドポイントは全て **YYYY-MM-DD** 形式。  
基本的に API 側はフォーマット検証を行わず、不正な形式の場合は R2 の 404 として扱われる。  
**例外**: `/edinet/document-list/{date}` と `/edinet/filing-index/v2/{date}` は API 側で形式を検証し、不正な場合は 422 を返す。  
クライアント側でバリデーションすること。

### year_month パラメータの形式

`{year_month}` を受け付けるエンドポイントは全て **YYYY-MM** 形式。  
`/earnings-calendar/domestic/monthly/{year_month}` と `/earnings-calendar/overseas/monthly/{year_month}` は API 側で 422 を返す。  
その他の `year_month` エンドポイントはフォーマット検証を行わない。

---

## 更新単位

| エンドポイントグループ | 更新タイミング | 備考 |
|------------------------|----------------|------|
| `/econ-calendar/weekly` | 平日 1日1回（01:00 UTC） | 実績値マージ後に publish。**ポーリング不要** |
| `/econ-calendar/weekly/meta` | 平日 1日1回（01:00 UTC） | 同上 |
| `/ranking/*` | publish 時（通常は営業日ごと想定） | market_info の日次バッチ完了後。API は manifest の実内容を正とする |
| `/ranking-enriched/*` | publish 時（通常は営業日ごと想定） | stock-ranking-enriched が publish された場合 |
| `/us-ranking/*` | publish 時（通常は営業日ごと想定） | 同上 |
| `/topix33/*` | publish 時（通常は営業日ごと想定） | 同上 |
| `/nikkei/*` | publish 時（通常は営業日ごと想定） | 同上 |
| `/market-calendar/jpx-closed` | 不定期（年次更新） | 休場日カレンダー更新時 |
| `/market-calendar/us-closed` | 不定期（年次更新） | 休場日カレンダー更新時 |
| `/earnings-calendar/domestic/*` | 不定期 | 決算データ更新時 |
| `/earnings-calendar/overseas/*` | 不定期 | 決算データ更新時 |
| `/edinet/document-list/*` | 平日 1日1回 | 週末・祝日は件数 0 の場合あり |
| `/edinet/filing-index/v2/*` | market_info publish時 | 過去日も取下げ・書類情報修正・開示状態変更で再publishされ得る。datedも6時間の可変cache |
| `/edinet/large-holding/v1/*` | market_info compact publish時 | 大量保有compact。過去日も訂正・取下げ等で再publishされ得るためdatedも6時間の可変cache |
| `/tdnet/disclosures/*` | 平日 1日1回 | TDNET 全適時開示一覧。PDF は再配信せず原文 URL を返す |
| `/private/yutai/comparisons/receipts/*` | 明示的private履歴保存時 | SHA固定receiptと参照report。サーバーcacheなし・private,no-store |
| `/private/shikiho/summary/query` | 明示的な発行号別 private release 保存時 | SHA固定・private,no-store |
| `/private/tdnet/dividend-sources/*` | 明示的private publish時 | 銘柄別manifest／digest固定document。サーバーcacheなし・private,no-store |
| `/private/tdnet/source-originals/*` | explicit private publish | Immutable digest-pinned original, exact official URL reference and pinned financial observation batch; private, no-store |
| `/disclosure-events/*` | 平日 1日1回 | 保存済みTDNET一覧から生成した優待変更・マイ銘柄向けイベント |
| `/sbi/credit/*` | 週次 | SBI 信用残高更新に合わせて publish |
| `/nikko/credit` | 不定期 | 銘柄追加・除外時 |
| `/yutai/manifest`, `/yutai/monthly/*` | 月次 | 月初に publish |
| `/yutai/launch-display/*` | 月次・随時 | Private R2 の launch-display JSON を返す。サーバー cache は6時間 |
| `/stock-prices/latest`, `/stock-prices/{trading_date}` | 価格ソース反映時 | 毎回 Private R2 から取得。日付指定も同日に更新される |
| `/yutai/stock-prices/latest` | 廃止 | 認証後に410と移行先 `/stock-prices/by-code/latest` を返す |
| `/stock-master/latest` | publish 時 | 銘柄マスター生成・publish 時。latest-only reference |
| `/market-rankings/market-cap/*` | 月次 | 月初に publish |
| `/market-rankings/dividend-yield/*` | 月次 | 月初に publish |
| `/investor-flow/*` | 週次 | JPX 公式 Excel 掲載後に publish |
| `/investor-flow/analysis/*` | 週次 | investor-flow raw JSON から market_info が分析サマリーを生成して publish |

---

## manifest パターン

`manifest` を持つエンドポイントは、利用可能な日付・月の一覧を返す。  
mini-tools はこの一覧を参照してから日次・月次データをリクエストすること。  
manifest に含まれない日付・月をリクエストした場合、404 が返る。

### EDINET Filing Index v2 の manifest / cache

`/edinet/filing-index/v2/manifest` は各 source date の digest と件数を返す。

```json
{
  "schema_version": "edinet-filing-index-manifest-v2",
  "generated_at": "2026-09-20T06:33:00Z",
  "latest": "2026-09-20",
  "entries": [
    {
      "date": "2026-09-20",
      "content_sha256": "...",
      "artifact_sha256": "...",
      "item_count": 1,
      "source_process_datetime": "2026-09-20 15:31"
    }
  ]
}
```

EDINET は取下げ、書類情報修正、開示・不開示状態変更により同じ source date が後から更新され得る。
そのため Filing Index v2 は日付指定 endpoint も immutable 24時間cacheには置かず、
`latest` / `manifest` と同じ可変6時間cacheを使用する。downstream は同一日付の
`content_sha256` 変更を正式な source revision として扱う。\n`artifact_sha256` は exact JSON bytes の整合性確認用。

### EDINET Large Holding compact v1 の manifest / cache

`/edinet/large-holding/v1/manifest` は各source dateのcompact semantic digestとexact artifact digestを返す。

```json
{
  "schema_version": "edinet-large-holding-compact-manifest-v1",
  "generated_at": "2026-09-21T00:01:00Z",
  "latest": "2026-09-20",
  "entries": [
    {
      "date": "2026-09-20",
      "content_sha256": "...",
      "artifact_sha256": "...",
      "item_count": 1,
      "filing_index_content_sha256": "..."
    }
  ]
}
```

EDINET source dateは訂正・取下げ等で後日更新され得るため、
日付指定endpointもimmutable 24時間cacheには置かず6時間のmutable cacheを使う。
downstreamは `content_sha256` の変化をcompact semantic revisionとして扱う。

### ranking / topix33 / nikkei の manifest

```json
{
  "latest": "YYYY-MM-DD",
  "dates": ["YYYY-MM-DD", ...]
}
```

※ topix33 / nikkei は `latest_date` キーを使う（`latest` ではない）。

`/ranking-enriched/manifest` は `ranking` と同じ `latest` / `dates` shape を返す。
日次 payload は `/ranking/{date}` と同じ base record fields に、`volumeSpikePct`, `per`, `pbr`, `tickCount`, `upCount`, `downCount`, `marketCapOkuYen`, `dividendYieldPct` を追加する。

### ranking / topix33 / nikkei の range response

`/ranking/range`, `/topix33/range`, `/nikkei/range` は manifest の `dates` から `from` / `to` に含まれる source date を選び、既存の日次 payload を `items[]` に束ねて返す。
Phase 1 は `bucket=day` のみ対応する。
Full payload を返すため、Phase 1 の range は最大 31 source dates までとし、超過時は 400 を返す。
Windows Task Scheduler の予定時刻ではなく、R2 の manifest に含まれる dates/latest metadata を正として range を解決する。

```json
{
  "family": "ranking",
  "from": "2026-04-01",
  "to": "2026-04-30",
  "bucket": "day",
  "schema_version": "range-v1",
  "manifest_version": "2026-05-19T16:10:00Z",
  "source_dates": ["2026-04-30", "2026-04-28"],
  "missing": [],
  "contains_latest": true,
  "items": []
}
```

`missing[]` は将来の部分取得許容用フィールドとして維持する。
Phase 1 では、manifest に含まれる source date の取得に失敗した場合、不完全な response を cache しないため request 全体を 502 にする。
休場日など manifest に含まれない日付は `source_dates` に入らず、`missing[]` にも入れない。

range response と、その元になる日次 object cache は `manifest_version` を cache key に含める。
これにより、過去日付の object が再publishされ manifest `generated_at` が更新された場合に、古い日次 cache と新しい manifest が混在しないようにする。

### ranking search response

広範囲の UI 検索では、full payload を返す `/ranking/range` ではなく、API 側で compact search index を作って該当結果だけ返す `/ranking/search` を使う。

```text
GET /ranking/search?from=2026-04-01&to=2026-05-19&q=トヨタ
GET /ranking/search?from=2026-04-01&to=2026-05-19&code=7203
GET /ranking/search?period=90d&market=東証プライム&ranking=値上がり率
```

`period` は `Nd` 形式で、Phase 1 は最大 `366d` とする。
`from` / `to` を直接指定した場合も、選択される source dates は最大 366 件までとし、超過時は 400 を返す。

Response:

```json
{
  "family": "ranking",
  "from": "2026-04-01",
  "to": "2026-05-19",
  "schema_version": "search-v1",
  "manifest_version": "2026-05-19T16:10:00Z",
  "source_dates": ["2026-05-19", "2026-05-18"],
  "missing": [],
  "contains_latest": true,
  "query": {
    "q": "トヨタ",
    "code": null,
    "market": null,
    "ranking": null
  },
  "items": [
    {
      "date": "2026-05-19",
      "market": "東証プライム",
      "ranking": "値上がり率",
      "rank": 12,
      "name": "トヨタ自動車",
      "code": "7203",
      "price": 1234.0,
      "change": 12.0,
      "changeRate": 1.23
    }
  ]
}
```

Search index は query ごとではなく、期間と `manifest_version` ごとにキャッシュする。
検索条件は cached index に毎回適用するため、同じ期間に対する複数検索で R2 読み込みを再利用できる。

```text
search-index:ranking:{from}:{to}:search-v1:{manifest_version}
```

R2 更新時の扱い:

- manifest の `latest` / `generated_at` が変われば `manifest_version` が変わり、新しい range/search cache と日次 object cache を使う。
- 過去日付の object を再publishする場合も、manifest の `generated_at` を更新すること。
- manifest metadata が変わらない object 差し替えは API が検知できず、TTL が切れるまで古い cache を返す可能性がある。
- source date の一部取得に失敗した search index は cache しない。request 全体を 502 にする。

### yutai の manifest

```json
{
  "latest_month": "YYYY-MM",
  "latest_path": "YYYY-MM.json",
  "months": [
    {
      "year": 2026,
      "month": 12,
      "path": "2026-12.json",
      "count": 233
    }
  ]
}
```

### yutai launch-display manifest

```json
{
  "schema_version": 1,
  "generated_at": "YYYY-MM-DDTHH:MM:SSZ",
  "source": "market_info_yutai_launch_display",
  "latest_month": "YYYY-MM",
  "latest_path": "latest.json",
  "months": [
    {
      "month": "YYYY-MM",
      "path": "YYYY-MM.json",
      "count": 288,
      "candidate_record_count": 292,
      "unverified_candidate_count": 9,
      "verification_mode": "verified_only",
      "conditions_available": 42,
      "auto_calculable": 33,
      "requires_user_valuation": 9
    }
  ]
}
```

`candidate_record_count`、`unverified_candidate_count`、`verification_mode` は、候補artifactとの対応関係を示すpublish metadataである。旧artifactでは省略されることがある。

月次payloadには、次のpublish metadataが含まれる場合がある。

```json
{
  "artifact_type": "yutai_launch_display",
  "verification_mode": "verified_only",
  "source_artifact_type": "minkabu_candidate",
  "candidate_record_count": 292,
  "unverified_candidate_count": 9
}
```

`programs[]` の `effective_from` / `effective_to` は、年度移行などで制度の適用期間を限定するための任意フィールドである。

`/yutai/launch-display/latest` は `yutai/launch-display/latest.json`、`/yutai/launch-display/monthly/{year_month}` は `yutai/launch-display/{year_month}.json` を読む。

### stock-master latest

`/stock-master/latest` は manifest を持たない latest-only reference endpoint。
`reference/stock-master/latest.json` をそのまま返す。

```json
[
  {
    "code": "7203",
    "name": "トヨタ自動車",
    "display_name": "トヨタ自動車",
    "abbrev_name": "トヨタ",
    "short_name2": null,
    "market": "プライム",
    "sector": "輸送用機器",
    "is_nikkei225": true,
    "earnings_next_date": "2026-06-10",
    "earnings_next_type": "本決算",
    "earnings_history": "2026-05-08",
    "yutai_months": null,
    "dividend_yield_pct": 2.5,
    "dividend_per_share": 117,
    "dividend_as_of": "2026-06-07",
    "as_of_date": "2026-06-08"
  }
]
```

`dividend_per_share` は `market_info` 側で `price×yield/100` から逆算した推定値。
確定配当金としては扱わない。

### /references

`/references` はテーマ性と業界特性の参照 artifact を返す。公開 endpoint は 5 本だけで、GPT Actions では必要な operation のみ allowlist する。

| Endpoint | 説明 | HTTP Cache-Control |
|---|---|---|
| `/references/policy-themes/manifest` | 現行 generation の manifest | `public, max-age=300` |
| `/references/policy-themes` | 政策テーマの compact index | `public, max-age=300` |
| `/references/policy-themes/{field_id}` | 政策テーマ1件の詳細 | `public, max-age=300` |
| `/references/industries` | 業界分析の compact index | `public, max-age=300` |
| `/references/industries/{industry_id}` | 業界分析1件の詳細 | `public, max-age=300` |

`manifest` には `generation_id` と `object_root` が入る。`object_root` は `generations/{generation_id}` で、index/detail はこの root 配下の object を読む。
`market_info` 側で手動 publish された generation が更新点で、`market-info-api` は generation を作らない。

`policy-themes` / `industries` の list は `cursor` と `limit` でページングする。`cursor` は前回レスポンスの `next_cursor` を渡し、無効な cursor は 422。
`field_id` は 1〜17、`industry_id` は 1〜13。範囲外は 422。
detail が current generation に存在しない場合は 404、R2 取得失敗や形状不一致は 502。

manifest は 6h の server cache、policy / industry の index と detail は generation-scoped key で 24h の内部 cache で扱う。HTTP 上の public cache-control は短い mutable cache（`max-age=300`）とする。
serialized payload の運用目安は 40k 未満を通常、50k 以上で warning、60k 以上で failure。

### market-rankings の manifest

```json
{
  "latest": "YYYY-MM",
  "months": ["YYYY-MM", ...],
  "generatedAt": "YYYY-MM-DDTHH:MM:SSZ"
}
```

### earnings-calendar の manifest

```json
{
  "as_of_date": "YYYY-MM-DD",
  "current_window": {
    "from": "YYYY-MM-DD",
    "to": "YYYY-MM-DD"
  },
  "months": [
    {
      "id": "YYYY-MM",
      "year": 2026,
      "month": 4,
      "path": "monthly/YYYY-MM.json",
      "partial": false,
      "bucket": "current"
    }
  ]
}
```

国内・海外とも同じ manifest shape を返す。

### investor-flow の manifest

```json
{
  "data_source": "JPX",
  "latest": {
    "start_date": "YYYY-MM-DD",
    "end_date": "YYYY-MM-DD",
    "path": "investor_flow_YYYY-MM-DD_to_YYYY-MM-DD.json"
  },
  "weeks": [
    {
      "start_date": "YYYY-MM-DD",
      "end_date": "YYYY-MM-DD",
      "path": "investor_flow_YYYY-MM-DD_to_YYYY-MM-DD.json"
    }
  ],
  "generated_at_jst": "YYYY-MM-DDTHH:MM:SS+09:00"
}
```

`/investor-flow/weeks/{start_date}/{end_date}` は `investor-flow/investor_flow_{start_date}_to_{end_date}.json` を読む。
`start_date` / `end_date` は YYYY-MM-DD 形式で、API 側で 422 を返す。

### investor-flow analysis の manifest

```json
{
  "data_source": "JPX",
  "schema_version": "investor-flow-analysis-v1",
  "latest": {
    "start_date": "YYYY-MM-DD",
    "end_date": "YYYY-MM-DD",
    "path": "investor_flow_analysis_YYYY-MM-DD_to_YYYY-MM-DD.json"
  },
  "weeks": [
    {
      "start_date": "YYYY-MM-DD",
      "end_date": "YYYY-MM-DD",
      "path": "investor_flow_analysis_YYYY-MM-DD_to_YYYY-MM-DD.json"
    }
  ],
  "generated_at_jst": "YYYY-MM-DDTHH:MM:SS+09:00"
}
```

`/investor-flow/analysis/latest` と `/investor-flow/analysis/weeks/{start_date}/{end_date}` は、raw JSON から生成済みの分析サマリーを返す。
API は分析計算を行わず、`investor-flow-analysis/latest.json` または
`investor-flow-analysis/investor_flow_analysis_{start_date}_to_{end_date}.json` を読む。

主な payload fields:

- `summary`: 最大買い越し・最大売り越し
- `buy_composition` / `sell_composition`: 構成比。`group` により `total` と `commission` を分ける
- `net_ranking`: 買い越し・売り越し金額の絶対値ランキング
- `reversals`: 前週から買い越し/売り越しが反転した主体
- `streaks`: 同方向の継続週数
- `major_flows`: 主要主体の買い・売り・差引

`start_date` / `end_date` は YYYY-MM-DD 形式で、API 側で 422 を返す。

---

## 認証

### 統合株価

`/stock-prices/latest` と `/stock-prices/{trading_date}` はサーバー間の専用
`STOCK_PRICES_API_KEY` を要求し、既存の公開・優待用キーでは認証しない。
Private R2 の `stock-prices/latest.json` と `stock-prices/daily/YYYY-MM-DD.json` から、
取引日、版、銘柄コードと円建て株価だけを返す。内部の出典・取得状態を返さない。
日付と内容の一致を検証し、リクエストごとに保存先を読む。
対象コードの欠損は空配列、対象スナップショットの欠損は404、取得エラーは502とする。

### 現状

既存の公開 endpoint は認証なし。Cloud Run 自体は公開アクセスを許可している。
`MARKET_INFO_API_KEY` は全体認証用の予約値で、現在は未実装。

`GET /yutai/stock-prices/latest` と `GET /yutai/launch-display/*` は `Authorization: Bearer <token>` を必須とする。
照合値はサーバー環境変数 `YUTAI_STOCK_PRICES_API_KEY` であり、未設定時も公開せず
503で fail closed する。token がない、または不一致なら401を返す。

この token と Private R2 credentials は market-info-api / mini-tools のサーバー間だけで
扱う。mini-tools のブラウザーは、自身の Premium session を mini-tools backend に提示する。
mini-tools backend が Premium を検証した後に、この Bearer token を付けて本 endpoint を呼ぶ。
token をブラウザー、HTML、JavaScript bundle、`NEXT_PUBLIC_*` へ含めてはならない。

レスポンスは `Cache-Control: private, no-store` とする。Cloud Run process 内では
投資部門別の `latest` / `manifest` は30秒 cacheし、R2 readはリクエストごとには発生しない。

---

## 2026-04-10 Response Validation Incident

2026-04-10 JST に、`/yutai/manifest`、`/nikko/credit`、`/nikkei/{date}` の一部で
FastAPI の response validation による 500 が発生した。

原因は `market_info` の実 payload と `market-info-api` の `response_model` の不一致。

- `/yutai/manifest`
  - 実 payload の `months` は `[{year, month, path, count}, ...]`
  - API 側は `list[str]` として定義していた
- `/nikko/credit`
  - 実 payload の `available_shares` は `int | null`
  - API 側は `int` 固定で定義していた
- `/nikkei/{date}`
  - 実 payload の `records[]` は full-universe rows で `rank` を持たない
  - API 側は `top_positive` / `top_negative` と同じ ranked item model を流用していた

混入経路:

- `33f4efc` `feat: ranking / nikkei / topix33 / sbi / nikko / yutai に response_model を追加する (#16)`
- このコミットで OpenAPI 用の `response_model` を追加した際、3 endpoint の型を簡略化しすぎた
- 同時に更新した router unit test も簡略 mock のままで、`market_info` 実 payload を通す検証になっていなかった

再発防止:

- downstream contract を持つ endpoint の `response_model` は、`market_info` の実 payload shape または source-of-truth schema に合わせる
- router unit test には、簡略 mock だけでなく `market_info` 実 artifact shape をそのまま流す回帰ケースを含める
- `extra="allow"` は未知フィールド追加には有効だが、必須 key の型違い・nullable 不一致・配列要素 shape 不一致は防げない前提でレビューする

---

## 2026-05-03 yutai R2 パス不一致調査（Claude Code による判断）

**調査日**: 2026-05-03  
**判断者**: Claude Code（claude-sonnet-4-6）  
**ステータス**: API 修正待ち（`_PREFIX` 変更で解消見込み）

### 事象

mini-tools の優待ツールが `generated_at: 2026/03/29 01:58` と古い日付を表示していた。

### 調査結果

R2 上に **2つの独立したパスが存在する**ことを確認した。

| R2 パス | manifest generated_at | 月別ファイル状態 |
|---|---|---|
| `yutai/` | 2026-05-02T12:20:54Z ✅ | 全12ヶ月 HTTP 200（05〜08は5/2更新） |
| `yutai/monthly/` | 2026-03-29T00:39:57Z ❌ | 全12ヶ月 HTTP 200（全部3/28のまま） |

- `market_info` の publish パイプラインは `YUTAI_PUBLISH_PREFIX=yutai`（システム環境変数）で動いており、**`yutai/` に正常に書き続けている**。2026-05-02にも実行済み。
- `market-info-api` の `app/routers/yutai.py` の `_PREFIX = "yutai/monthly"` が古いパスを指しているため、新しいデータが届いていない。
- `yutai/monthly/` は過去に別の prefix 設定で書かれたと推定される。現在は誰も更新していない。

### Claude Code の判断根拠

`app/routers/yutai.py:10` の `_PREFIX` を `"yutai/monthly"` → `"yutai"` に変更することを推奨する。

**根拠として確認した事実：**
1. `yutai/` に全12ヶ月（2026-01〜2026-12）が存在し全て HTTP 200 を返すことを curl で直接確認した
2. `market_info` の環境変数 `YUTAI_PUBLISH_PREFIX=yutai` が設定済みであり、今後の publish も `yutai/` に書き続ける
3. `yutai/monthly/` を更新する publish 設定は現在存在しない（放棄済みパス）

**この判断はあくまで Claude Code による調査に基づくもの。** 修正前に人間によるレビューを推奨する。

### リスク

- `yutai/` の全月データが本当に正しい内容かどうかは、ファイルの存在と `generated_at` 以上の内容検証は行っていない
- `YUTAI_PUBLISH_PREFIX` が将来変更された場合、同じ問題が再発する

---

## キャッシュ

### TTL 設計ルール

TTL はデータの**可変性**によって 2 種類に分ける。TTL はサーバー側キャッシュの話であり、クライアントのポーリング間隔とは独立した概念。

**前提**: このシステムの最短更新間隔は **1日1回（24時間）**。TTL は必ず当該データの更新間隔より短くすること（TTL ≥ 更新間隔だと古いデータを返し続ける）。

| 種別 | 定義 | TTL | 導出根拠 |
|---|---|---|---|
| **可変データ**（latest / manifest） | 次回 publish で上書きされる | **6時間** | 最短更新間隔 24時間 × 1/4。1更新サイクルで最低 4 回は新鮮なデータを取得できる |
| **不変データ**（過去日次・月次・generation index / detail） | publish 後に内容が変わらない | **24時間** | immutable なので Cloud Run インスタンス稼働中は再取得不要 |

> この TTL 設計は market_info の publish スケジュールに依存する。**最短更新間隔が 24時間未満に変わった場合は TTL を合わせて見直すこと**。設計ルールの正本は `market_info/docs/reference/policy_decision_rules.md` を参照。

上表はCloud Runプロセス内キャッシュのTTLであり、HTTPレスポンスキャッシュとは別レイヤー。
開示イベントでは次のHTTP `Cache-Control`を返す。

| Endpoint | HTTP Cache-Control | 理由 |
|---|---|---|
| `/disclosure-events/{date}` | `public, max-age=31536000, immutable` | 日付別artifactはpublish後に変更しない |
| `/disclosure-events/manifest` | `public, max-age=300` | 新しい日付の追加を5分以内に確認する |
| `/disclosure-events/latest` | `public, max-age=300` | 次回publishで参照先内容が変わる |
| `/stock-prices/latest`, `/stock-prices/{trading_date}` | `private, no-store` | 統合株価の日次版と最新データをキャッシュしない |
| `/yutai/stock-prices/latest` | `private, no-store` | Premium向け株価をブラウザー/CDNへ保存させない |
| `/yutai/launch-display/*` | `private, no-store` | Premium向け優待条件・計算用データをブラウザー/CDNへ保存させない |

ブラウザキャッシュは通信量削減の補助であり、永続保存先ではない。端末やブラウザが
キャッシュを削除した場合は同じ日付別endpointを再取得すればよい。

TTL の実装値は `app/cache.py` の `_MANIFEST_TTL`（21600秒）/ `_DAY_TTL`（86400秒）を参照。
range response は latest/current period を含む場合 `_MANIFEST_TTL`、過去 immutable source のみの場合 `_DAY_TTL` を使う。
search index も同じ TTL 方針を使う。
API-side cache、range/search endpoint、または新しい R2 publish artifact を追加する前に、[`resource-usage.md`](resource-usage.md) の free-tier / measured-size / checklist を確認すること。
テスト時は R2 への実リクエストをモックするか、キャッシュをクリアして確認すること。

### ポーリングについて

ポーリング間隔はクライアント側の判断。クライアントは**データの更新頻度**に基づいて決定すること（TTL ではなく）。  
全データは最短でも 1日1回の更新のため、ポーリング自体が不要なケースがほとんど。  
更新頻度は「更新単位」テーブルを参照。

### 設計根拠: `_locks` に `defaultdict` を採用した理由

`cache.py` の Lock 管理に `defaultdict(asyncio.Lock)` を使用している。

**背景**: TTL キャッシュのエントリが期限切れで消えても、Lock は自動で消えない。  
手動管理（`dict` + if チェック）では Lock が無限に蓄積するメモリリークが発生する。

**選択肢と判断**:

| 方式 | メリット | デメリット |
|------|----------|-----------|
| `dict` + if チェック（旧） | シンプル | Lock が蓄積し続ける |
| `defaultdict(asyncio.Lock)` | 生成ロジックが簡潔、race condition なし | Lock は消えない（ただし key 数に上限あり） |
| `WeakValueDictionary` | Lock が GC で回収される | 実装が複雑、このユースケースでは過剰 |

key 数は「router 数 × 日付数」で上限が実質あるため、`defaultdict` で十分と判断。

## Domestic market date provenance and immutable observations

`/ranking`, `/nikkei`, `/topix33` retain old dated URLs and manifest keys. `date` / `dates` / `latest` / `latest_date` are save/lookup dates; they do not certify trading days. Optional typed `observation` contains acquisition UUID, source identity, nullable source `market_date`, explicit_source/unknown `date_basis`, nullable source timestamp and collection timestamp, representation generation timestamp and input SHA256.

Manifest `snapshots[save_date]` contains `observation` and `snapshot_file` (snapshots/<sha256>.json). The latest save date's observation is also at the top level. `latest_market_observation` separately points to the greatest explicitly sourced market date, or null. Existing artifacts without metadata are accepted without inferring source dates or acquisition times.

For dated reads, API resolves the current manifest reference and validates immutable content hash, observation identity and save date. Snapshot cache uses the immutable object key and `_DAY_TTL`. Legacy aliases use `_MANIFEST_TTL` because same-day publication can overwrite them. Manifest TTL remains `_MANIFEST_TTL`; automatic visibility can lag up to that 6-hour cache period. No user retry/confirmation is needed to certify dates, and a later acquisition never certifies older unknown data.

Producer acquisition -> raw receipt -> normalized input -> JSON snapshot -> manifest -> API -> UI is the date responsibility chain. The API does not infer ranking or contribution dates from the independent index summary. Missing source-day metadata is UNKNOWN, never an API-generated proof of correctness.

Rollback consumer/API then producer, preserving old aliases and all snapshots/receipts. No production backfill or object rewrite is part of these changes.

## 国内市場3種の可変manifest（2026-10-24）

ランキング・TOPIX33・寄与度のmanifestのみAPI内TTL30秒、期限後は新規取得を待つ。R2への要求はno-cacheで再検証し、可変date/manifest URLのHTTP応答はno-store。不変snapshotは従来の24時間保持。同日再取得はsnapshot参照の変更で反映する。投資部門別の可変4種も30秒へ移行する。他ドメインの6時間TTLは変更しない。取得失敗を旧manifestで成功扱いせず502とする。R2接続はlifespan内で共有し終了時にcloseする。


### 投資部門別売買の公開更新

`/investor-flow/latest`, `/investor-flow/manifest`, `/investor-flow/analysis/latest`, `/investor-flow/analysis/manifest` はAPI内TTL30秒、HTTP no-store。R2への取得はno-cacheで再検証する。週指定snapshotの24時間TTLは維持する。失敗した再検証を古い値による成功に置き換えない。画面の60秒確認と合わせ、通常の公開完了から約90秒＋通信時間以内を更新目標とする（SLA実測ではない）。APIの再配備を通常更新の手順にしない。


## TDNET可変データの鮮度と確認手順

### 決定と境界（2026-10-28）

10/27公開後、R2と日付指定APIは新しくても、`/tdnet/disclosures/latest` と `/disclosure-events/manifest` がAPIプロセスの6時間cacheに残った。再配備による解消を通常運用の前提にしないため、次の5経路は無検証のTTL cacheを利用しない。

- `/tdnet/disclosures/latest`
- `/tdnet/router-events/latest`、`/tdnet/router-events/manifest`
- `/disclosure-events/latest`、`/disclosure-events/manifest`

共通定義は `app/tdnet_cache_policy.py`。各要求でR2をGETし `Cache-Control: no-cache` を指定する。ETagと本文があれば `If-None-Match` を付け、上流304では保持本文を再利用、変更時の200だけで新しい全文とETagを保持する。APIの成功・既存エラー応答は `Cache-Control: no-store` とする。古いインプロセスentryが残っていても使用せず、上流失敗時に古い本文を返さない。HTTPエラー変換は既存契約を維持する。R2未反映・障害をAPIが新しい成功値として推測しない。

正本と公開writerは従来どおりmarket_info/R2、APIはHTTP提供とcache方針、consumerは取得・表示を担当する。DB・認証境界・Local/Cloud配置・公開schemaは変更しない。Workspace Coreの既存全体設計（`docs/personal-system-architecture-context.md`）にある役割分担を維持する内部修正であり、新規DBや公開通知サービスは追加しない。

日付指定3経路は24時間の不変cacheを維持する。複数R2 objectの公開は単一トランザクションではないため、公開途中の5経路を同一generationとして固定する保証は追加しない。公開完了後の次の要求が、その時点のR2 objectを反映する。既に開始済みの要求や、旧版が返したHTTP cacheが残る移行期間を遡って更新するものではない。開いた画面へのpush/自動ポーリング追加も本API修正の範囲外。

TTL短縮だけでは期限内の古い本文が残るため、対象を5経路に絞り毎回再取得を選択した。共有httpx client/timeoutを再利用し、新規依存は追加しない。R2への確認GETと待ち時間は要求ごとに発生するが、変更なしの304ではJSON本文転送を省く。全APIのcacheを無効化しない。

### ローカル受入確認

```powershell
python -m pytest tests/test_tdnet_freshness.py tests/test_tdnet_etag.py -q
python -m pytest -q
python -m ruff check .
```

実artifactと同じshapeのfixtureとHTTP MockTransportを使用し、APIと実際のcache/R2 client層を通す。実サイト取得・R2書込み・本番配備を行うテストではない。

1. 同じAPIプロセスで旧JSONを取得後、R2応答を新JSONへ変更。待機・cache破棄・再起動なしで次の5経路要求が新JSONになる。
2. 同じ対象日の本文またはmanifest生成日時だけを更新しても、次の要求で更新内容を返す。
3. 成功後に404/503/timeout/不正JSON/非object応答へ変え、古い本文が返らず既存のHTTPエラーとno-storeになる。回復後の次要求は成功する。
4. 上流GETは可変5objectだけno-cache、日付指定3経路は従来のcacheとHTTP方針を維持。
5. 別API familyのcacheを無効化しないことを関連suiteで確認する。

### 本番受入と切戻し

配備前に明示承認を得る。本番では3dated/3latest/2manifestをR2のJSONと照合し、可変5応答のno-store、旧履歴不変、更新後の次要求を確認する。検証目的で本番R2を上書きしない。結果はPRに記録し、この手順へ実施済みチェックを埋め込まない。

切戻しは旧API image/revisionへtrafficを戻す。データ移行はないが、旧6時間cacheの挙動へ戻る。再配備後に過去のブラウザーcacheを即時失効させる保証や、上流R2公開の巻戻しは含めない。


### ETagによる条件付き本文再利用

保持単位はR2の完全URL（originを含む）で、対象は可変5objectのみ。生JSON bytesとETagをプロセス内LRUへ合計8MiBまで保持する。304で再利用するたびに新しいdictへparseし、呼出側の変更を保持本文へ反映させない。TTLで再確認を省略しない。同一objectの取得は直列化し、先に完了した新しい状態を遅い要求が巻き戻す競合を避ける。

| 上流応答 | APIの扱い |
|---|---|
| 初回200 / ETag変更で200 | JSON objectを検証して返し、ETagと本文を置換 |
| 条件付きGETの304 | 今回の上流確認に成功した保持本文を再利用し、APIクライアントへ通常の200/JSONを返す |
| 404/5xx/timeout/不正JSON/非object/不整合304 | 古い本文を成功として返さず、保持entryを破棄して既存エラー契約を返す |
| ETagなし/不正、8MiB超 | 有効な200本文は返すが保持せず、次回は無条件GET。304だけでは復旧させない |
| LRU eviction後 | 本文がないため無条件GET。有効なETag/上限内の200本文を再保持する |

HTTP GETの弱いETag比較（`W/`と同じopaque tag）は許可し、304のETag省略も許可する。304に異なるETagが付いた場合や、保持本文なしの304、部分応答206はエラーにする。取得失敗/取得処理中cancel後の次要求は無条件GETから再開する。shutdownでclient/保持本文/lockを破棄する。

追加受入: 200→304→200→304で上流本文が初回/変更時だけ転送されること、弱いETag/省略304、異常304、ETag欠落、保持上限/eviction、別origin、呼出側dict変更、同時要求、cancel後の破棄を検証する。実R2の条件付きGET確認は読取専用で行い、更新イベント自体は合成HTTP fixtureで再現する。

JSONのNaN/Infinity/-Infinityやfloat範囲外の数値は200/保持本文の両方で拒否する。ETagはHTTPXのstr headerへ安全に転送できるASCIIだけを保持し、非ASCIIは有効な本文を返してもvalidator保持を省略する。保持上限はin-flight本文/parse領域を含まず、5秒のnetwork timeoutは同一object lockの待ち時間を含まない。

公開JSONは厳密UTF-8（UTF-8 BOMは許容）でdecodeし、200と304再利用の両方で、文字列値/キー中の未対サロゲートを保持前に拒否する。有効なサロゲートペア（絵文字等）は許可する。

## Private credit history

`GET /private/credit-inventory/history` is an owner-scoped private extraction
route, separate from public `/nikko/credit` and `/sbi/credit/*`. It requires a
nonempty dedicated `CREDIT_HISTORY_API_KEY` Bearer token and dedicated
`CREDIT_HISTORY_PRIVATE_BUCKET/ENDPOINT/ACCESS_KEY_ID/SECRET_ACCESS_KEY` settings
(optional REGION=auto). No public/common/yutai setting is reused. Provisioning,
bucket privacy, source terms and production rollout remain unverified and require
separate approval. Codes are filters, not user authorization. No owner/DB lookup
or target selection occurs in this API.

| Family | Update unit | HTTP/cache | Input/read bounds |
| --- | --- | --- | --- |
| private credit history | immutable broker-month + generation manifest; mutable manifest pointer | private,no-store; no retained monthly cache | 20 codes,367 inclusive days,100 rows/256KiB per page; 48MiB per monthly object; one month loaded per page, bounded by its declared size |
| private credit coverage | same immutable broker-months and one pinned generation for both brokers | private,no-store; no retained monthly cache | 5000 codes,31 inclusive days,128KiB request,4MiB response; read each selected monthly object once (up to six across three calendar months) |

Wire authority is `app/credit_history_wire.py`, mirrored from the producer's
`schemas/credit_inventory_history.py`. Fixture
`tests/fixtures/credit_inventory_daily_builder_shape.json` was generated by the
actual producer builder from synthetic CSVs (not real brokerage records).
Manifest entry keys/dates/counts and monthly source identities/types are strictly
validated; canonical byte SHA and size must match before extraction. First page
reads mutable manifest, fixed generation and one month; subsequent pages read
fixed generation and one month. Cursors are signed and bound to canonical
broker/codes/date range; rotating the API key invalidates existing cursors.

`complete` is pagination completion only. `not_attested` source completeness
never changes. Days with no source snapshot are absent. A requested code absent
from an observed snapshot has `record:null`. `missing_months` covers the whole
query and stays identical across pages. A missing monthly object or pinned
generation fails; a partial traversal is not full history. No quantity/status is
forward-filled and no live orderability is inferred. Serial loading is limited to
one request per process; parsed memory and real concurrency/latency need live
measurement before deployment. No automatic expiry/deletion/rollback exists.

| Status | Meaning |
| --- | --- |
| 400 | invalid/tampered cursor, changed query or impossible position |
| 401 | absent/incorrect bearer token |
| 409 | pinned generation/source vanished during continuation; restart explicitly |
| 422 | invalid broker/codes/date range |
| 502 | upstream failure, invalid shape/identity/digest/size |
| 503 | absent authentication/storage config or initial source unavailable |

Rollback: disable the route by clearing its dedicated key, preserving public
routes and immutable generations. Storage pointer rollback is a separately
approved producer operation. No silent fallback to public data or a partial page.

Acceptance is one code's CSV→artifact→authenticated API→Stock Notes persisted
observation→consultation read, matching source SHA/dates/zero/null/restock and
idempotent replay. Local synthetic tests alone do not establish production
acceptance or source-use rights.

`POST /private/credit-inventory/coverage` reuses the dedicated history authorization,
manifest validation and single-process read gate. Both brokers are evaluated against
the same pinned generation. Each broker-month is parsed once, in calendar order;
only compact per-code counters and fields from the last observed day are retained
between monthly reads. Coverage requests are serialized separately; the shared
history read gate is held for the manifest pin and each monthly read/aggregation,
then released after dropping the full monthly object so queued detailed reads can
proceed between coverage months. No monthly cache, secondary database, or write is required.
The response lists the requested codes in sorted order per successful broker.
`source_row_count` counts observed dates containing the requested code, regardless
of quantity or eligibility; `latest_record` is restricted to broker-native fields
and null when the last observed snapshot omits that code. Empty `snapshot_dates`
and missing months retain their distinct meanings. A broker whose artifact cannot
be fetched or validated has `status=upstream_unavailable`, no stocks or dates,
null latest timestamp, and empty missing months. The other broker remains usable.
Manifest failures reject the entire request via the existing 502/503 contract.
Malformed, duplicate or out-of-range filters return 422 and oversized requests
return 413. Both routes share the serial gate and no-store policy; latest pointer
reads, generation verification, source bounds and no-forward-fill remain unchanged.
Roll back the coverage consumer to its prior history path before removing coverage.


## Private TDNET dividend source delivery

The dedicated `DIVIDEND_SOURCE_API_KEY` is a single Stock Notes backend credential,
not a per-user ownership token. Missing configuration returns503, invalid/missing
Bearer returns401 before any private storage read. Dedicated
`DIVIDEND_SOURCE_PRIVATE_*` storage settings have no public or other-product
fallback. Code is a selection filter, not an authorization claim. Do not expose
this backend credential in browsers. Multi-tenant use is not supported.

The four-character uppercase/alphanumeric security code selects
`tdnet/dividend-source/v1/by-code/{code}/manifest.json`. The reader validates strict
`tdnet-dividend-private-manifest-v1` fields, code, unique ordered entries (1–20),
source hashes and official dates, then requires byte-identical content at
`manifests/{manifest_sha256}.json`. Manifest limit is256KiB. Each authorized
artifact is limited to32MiB and selected by disclosure ID and exact SHA, never a
caller-controlled object key/URL. The reader verifies stored length, SHA, raw
issuer (`code + 0`), official date/ID, extraction status and source input hashes.
Full financial semantics remain the Stock Notes strict consumer's responsibility.

Both endpoints return exact stored JSON bytes with `X-Content-SHA256`; no JSON
reserialization and no process retention cache. Successful responses and handled authentication, validation, and storage errors
from these endpoints use `Cache-Control: private, no-store`. Private reads
are serialized per API process to bound simultaneous artifact allocations.

404 means the code is not saved or a requested artifact is not shared for that
code; it is never a zero dividend or evidence of full source coverage.503 means
unconfigured/unavailable/invalid private storage, identity or digest. A missing
immutable snapshot/document referenced by an existing manifest is503. Partial,
ambiguous/conflict/unsupported extraction status is preserved, not promoted to
Canonical acceptance. API calls never trigger official acquisition or DB writes.
Existing public TDNET contracts remain unchanged.

The initial delivery profile does not retain raw official attachments in R2.
The reader rejects `raw_retention=retained_private` and non-null
`private_evidence_key` rather than presenting local packet-relative files as
cloud-backed offline evidence. Source input hash lists are sorted/unique and
limited to200; a disclosure ID cannot claim conflicting official dates in the
same manifest. These checks do not replace full Stock source-contract validation.

Private SDK read concurrency is capped by an in-thread nonblocking semaphore;
a cancelled HTTP caller cannot release the worker's slot while its SDK call is
still active. Busy readers fail503 without opening another connection. SDK retries
are disabled for this path. Body reads use one-byte chunks with elapsed checks
before/after each byte against a30-second budget (including SDK setup/header
receipt in elapsed accounting), plus5-second connect/10-second socket inactivity
timeouts. These are not a hard process-level wall-clock kill switch for header
receipt; a thread can outlive cancellation until its I/O terminates. It keeps the
single worker slot while it does so, preventing unbounded abandoned readers.
Large artifacts can fail the elapsed budget safely rather than hold resources.

## Private yutai comparison history

These read-only endpoints return the exact stored UTF-8 JSON after SHA/schema validation. The receipt endpoint reads at most 4KiB; the report endpoint reads one receipt plus its report (max4MiB). No cache/listing/latest inference, source acquisition, raw HTML/PDF delivery, canonical acceptance or personal data writes. The caller obtains the receipt digest from the producer's save result; this increment is not a searchable benefit catalog.

Dedicated bearer key is mandatory. Missing configured key ->503; missing/invalid bearer ->401; invalid digest ->400; unknown receipt (`NoSuchKey` only) ->404. A missing referenced report, digest/schema/summary mismatch, provider denial or timeout ->503, never empty success. Endpoint responses and framework404/405/redirect responses under this prefix are `private,no-store`. An unhandled server exception outside the handlers is not covered by this middleware guarantee. Return `X-Content-SHA256` on success; report bytes must match the receipt SHA/size, JPX snapshot hash, generated instant and coverage counts. No arbitrary R2 path is accepted.

`coverage` is row coverage, not completed official review. `pending` and `assessment_updated=false` are preserved. Sources remain local (`not_uploaded_local_assets_required`); this does not promise replayable Cloud originals. Same-URL text matching cannot prove benefit conditions unchanged. Wire models mirror market_info's comparison-observations-v1 and immutable history receipt.

Each admitted private read runs storage I/O and JSON/schema validation in a killable subprocess. One request is admitted per API process; busy requests fail503 rather than queueing SDK jobs. A dedicated supervisor thread uses subprocess.run/communicate with a30-second deadline over headers, body and parsing; timeout kills, drains stdout and reaps before releasing admission. A cancelled HTTP request does not cancel supervision: the slot remains held until completion/deadline, including repeated cancellation. Subprocess creation uses the operating system spawn mechanism; the deadline does not promise to preempt an OS spawn that itself stalls. This protects the main API event loop from slow headers or expensive validation. No new dependency or persistent worker is added.

Decode strictly as UTF-8; require explicit v1 schema/mode and pending markers. Wire timestamps must be timezone date-time strings with at most6 fractional digits, matching the producer microsecond precision; numeric/quoted epoch and excess precision are rejected. Before JSON graph allocation, cap nesting at24, container count40000, string-token count200000, unquoted value/key separators200000 and individual raw string length8192. Require at most10000 report rows and validate each row fail-first. These read-side limits may reject future large/multi-source reports even under4MiB; partition/version the producer before expansion. SDK requests also use5-second connect/10-second blocked-read timeouts and no retries, with bounded closed streams. Dedicated storage endpoints must be HTTPS without credentials/query/fragment. Privacy/IAM and deployed integration remain separate approval gates.

## Reviewed normalized Yutai source (2026-11-13)

Update unit is an immutable explicitly pinned release, no TTL/current inference. GET `/private/yutai/normalized/releases/{release_sha256}/records/{month}/{code}` reads reviewed V2, retains exact conditions and unknowns. 404=not saved in a partial release, never no benefit. 400 invalid selector, 401 auth rejected, 503 unconfigured/corrupt/unavailable/contended. Dedicated `YUTAI_NORMALIZED_API_KEY` and `YUTAI_NORMALIZED_PRIVATE_*` settings; no common/public fallback. Max release4MiB/response1MiB, isolated supervised reader hard timeout30s. Source-only; no Stock Notes canonical acceptance. New route unconfigured fails closed. Rollback consumer digest/deployment, never replace immutable history.

## Private TDnet original archive

既存 `DIVIDEND_SOURCE_API_KEY` と `DIVIDEND_SOURCE_PRIVATE_*` の認証・保存先を再利用します。この鍵の読取範囲に保存済みZIP/PDF原本が追加されます。新しい資格情報・公式サイト取得・writer・一覧探索は追加しません。明示されたcode/id/record SHAだけを読みます。recordは最大16KiBの厳格canonical JSON。contentはZIP4MiB/PDF16MiB以下でSHA・長さ・magicを検証します。取得の真正性や財務内容の検証ではありません。認証をselector検証とstorageより先に行い、401は認証不一致、400はselector不正、404はrecord未保存、503は認証未設定・読取不能・破損（record保存済みで原本blob欠落も含む）です。すべてprivate,no-store。成功応答はattachment/nosniff、record/content各digestはX-Content-SHA256、contentはX-Source-Record-SHA256も返します。既存source V1と別prefix tdnet/source-original/v1、mutable latestやmanifestはありません。


### 地域取引所で取得した PDF の照合

`tdnet-source-original-v1` の `official_url` は従来どおり TDnet または JPX の公式 URL です。TDnet の PDF が公式 URL の場合に限り、下表の銘柄・開示 ID・開示日・`content_sha256` と、取引所ごとの `retrieved_url` がすべて一致する保存済み原本も受け付けます。

- 名証の取得先は `https://www.nse.or.jp/listing/search/files/{disclosure_id}.pdf` です。開示 ID は TDnet の PDF と同一です。開示日は ID 内の日付と異なる場合があります。
- 福証の取得先は `https://www.fse.or.jp/files/lis_tkj/26110285590.pdf` です。

| 取引所 | 銘柄 | 開示 ID | 開示日 | `content_sha256` |
|---|---|---|---|---|
| 名証 | 3808 | 140120261105565227 | 2026-11-05 | `37a72bbdd6f792f3525af5a8e58fd43b9321ff3661ac58d6056a52ea4c9c6d47` |
| 名証 | 1869 | 140120261105565325 | 2026-11-05 | `c4129b808f16ec6540413218f76af1201baa139a855194984800290b5c2d3f19` |
| 名証 | 1869 | 140120261105565332 | 2026-11-05 | `c128c719d3ac2c5f788dded936d8be84d3e3770a3a01b74cf44b5e3aab6f83e8` |
| 名証 | 1869 | 140120261104564146 | 2026-11-05 | `45fadfbeb0e3a3bf1633af8788d6b4cba2e52cba11ca6292b10219982ee17e5f` |
| 名証 | 1869 | 140120261104564191 | 2026-11-05 | `8378e7b6a4b1c8260f4133c2263bb016c1c41716122920c056e0432633699193` |
| 名証 | 1869 | 140120261104564198 | 2026-11-05 | `ccdf0e8de2980b25d02fb879a519021c99acb81983ef83d2c0e33648cb31b987` |
| 福証 | 8559 | 140120261102562615 | 2026-11-02 | `66b90bddbf1ea9459364ac70d3249b7343faca1a405e3281124e24644c215114` |

ZIP や JPX を公式 URL とする原本には適用しません。クエリやフラグメントを含む取得先は拒否します。API は取得先へ接続せず、リダイレクトもたどりません。参照キーの SHA-256 は引き続き `official_url` から計算します。

### Original reference resolution

GET `/private/tdnet/source-originals/{security_code}/{disclosure_id}/references/{official_url_sha256}` resolves one exact official URL, not a latest/search/list API. `official_url_sha256` is lowercase SHA-256 of the ASCII `official_url`. Storage key is `tdnet/source-original/v1/by-code/{code}/documents/{id}/references/{official_url_sha256}.json`. Its body is byte-for-byte the existing canonical `tdnet-source-original-v1` metadata; no new body schema or mutable pointer is introduced. The producer creates this reference only after raw and pinned record readback. Existing references cannot be silently overwritten.

Before return, validate the full record, issuer/disclosure identity, official URL hash and equality with the separately committed pinned record. `X-Content-SHA256` is the returned metadata hash (`record_sha256`), **not** the URL hash. Consumers pin that record digest for the existing metadata/content reads and retain candidate-to-original URL validation. 404 means the exact reference is not yet saved: defer without treating this as no dividend or consuming an official-fetch failure. A saved reference with missing/mismatched pinned metadata is 503, as are corruption/storage errors. Existing authentication, attachment/nosniff and `private, no-store` apply. No official-site request, new credentials, storage write or automatic fallback occurs in this API. This extends the explicit code/id/record-SHA reader above only by a deterministic code/id/official-URL-SHA lookup; it does not enumerate saved records.


### Original content read bounds

Only original `/content` reads opt into available-byte chunks of at most64KiB from the locked botocore `StreamingBody` / urllib3 `HTTPResponse.read1(..., decode_content=False)` transport. This avoids millions of one-byte SDK calls for multi-megabyte PDF originals without using filling `read(n)` calls that can defeat elapsed checks under a slow trickle. Unsupported stream implementations retain the existing one-byte read fallback. Metadata and other private JSON readers retain their existing path.

Original reads still enforce the30s elapsed budget before and after every chunk,5s connect/10s blocked-read socket timeouts, no retries, ZIP4MiB/PDF8MiB maximum, exact declared byte length, SHA and magic. A cancelled HTTP caller does not release the worker slot until the stream/client close. This change does not raise client timeouts, content limits, concurrency or permissions.


The available-byte path bypasses the SDK wrapper's byte counter and any `StreamingChecksumBody` read-time checksum validation. The route therefore retains its independent exact length check and must validate the metadata-pinned SHA-256 and file magic before returning any content. It does not rely on an S3 response checksum or treat transport success as integrity success. `decode_content=False` preserves encoded wire bytes without allocating their decompressed form; bytes differing from the retained original fail the pinned content check.


## TDnet確定日データの訂正リビジョン

2026-11-12と2026-11-13のページ欠落訂正は `historical_pagination_gap` を使う。既存の確定日訂正と同じ公開キー・検証・レスポンス形式で提供し、この理由はこの2日だけ受理する。11月12日版は公式12ページ・1,180件と、5件の対象開示を確認する。旧版の件数と全件の保持は公開前に取得側で検証する。

`/tdnet/disclosures/{date}`、`/disclosure-events/{date}`、`/tdnet/router-events/{date}`
は通常日のJSONと既存cache契約を維持する。訂正日は公開R2の
`tdnet/corrections/v1/index.json`を毎回`Cache-Control: no-cache`で確認し、
release SHA256が固定する別の原本を読む。元の日付付きR2オブジェクトは変更しない。
訂正日の省略URLは`no-store`で、`Content-Location`が示す
`?revision=<release SHA256>` URLのみ不変cacheを許可する。レスポンスJSONと既存manifestのshapeは変更しない。
未知・別日・現在のindexと異なるrevisionは404、SHA形式不正は422。

indexが404の場合だけ訂正なしとして既存経路を使う。indexの不正・取得失敗、releaseまたは
4原本（一覧・イベント・router・intent）の欠落・SHA/対象日/shape/件数/intent不一致は
503・no-storeで停止し、旧データや空データへfallbackしない。indexは64KiB・最大500日、
releaseは16KiB、各原本は16MiB以内。検証済み不変原本のcacheはSHA単位・合計32MiB上限。

indexの`pending`がある間は、共有公開をまたぐ混在を防ぐためTDnetの可変5経路
（一覧latest、イベントlatest/manifest、router latest/manifest）と修復対象日の読取を503にする。
他の日付は利用可能。読取前後のindex照合で修復の開始・公開切替をまたいだ応答も停止する。
indexは公開物の参照契約であり、原資料の真正性そのものをSHAだけで証明するものではない。
すでにブラウザー・外部proxyが保持する旧日付URLの全cacheを消去する機能はない。
利用側は訂正応答の`Content-Location`を使用する。

### 非公開EDINET財務の更新単位
| エンドポイント | 更新単位 | キャッシュ |
|---|---|---|
| `/private/edinet/financials/{doc_id}/{artifact_sha256}` | 不変。Market Infoの期間統合済み成果物から版を選択 | HTTP private, no-store |

専用Bearerを使用。EDINET_FINANCIAL_API_KEY、EDINET_FINANCIAL_PRIVATE_ENDPOINT、EDINET_FINANCIAL_PRIVATE_ACCESS_KEY_ID、EDINET_FINANCIAL_PRIVATE_SECRET_ACCESS_KEY をサーバー側に設定する。R2認証は mini-tools-private のObject Read onlyを使用する。入力はdocIDとSHA-256のみ。400は入力不正、401は認証不正、404は指定版不在またはdocID不一致、503は未設定・上流障害・検証失敗。404は該当年度の財務データが存在しないことを意味しない。
## 四季報の非公開読み出し

`GET /private/shikiho/{code}` は `SHIKIHO_API_KEY` のBearer認証で、銘柄コードに対応する `shikiho/by-code/<code>/latest.json` だけを読む。保存先は `SHIKIHO_PRIVATE_R2_BUCKET` と `SHIKIHO_PRIVATE_R2_ENDPOINT`、読み取り専用認証は同接頭辞の `ACCESS_KEY_ID` と `SECRET_ACCESS_KEY` で設定する。
未保存は404、認証・保存先・保存データに問題がある場合は401または503。レスポンスは `Cache-Control: private, no-store`。

#### Shikiho read diagnostics (Stock Notes #708)

The existing status/body contract is preserved. Responses from the single-code
route include a generated canonical UUIDv4 in X-Request-ID, or echo a valid
canonical UUIDv4 supplied by the caller. Failures include X-Shikiho-Error:
authentication (401), not_found (404), or busy, timeout, unavailable, invalid_data,
configuration (503). Busy also returns Retry-After: 60. Retry only transient
failures after waiting; configuration and invalid_data need investigation.
Unrecognized storage failures are unavailable. No automatic SDK retry is added.

Sanitized JSON diagnostics contain the request ID, HTTP status, reason, stage and
elapsed time, never a security code, credential, response body or exception
text. Storage keeps its dedicated two worker slots, bounded object size and
elapsed budget; cancellation does not release a slot until the worker closes its
I/O. Existing no-store policy remains in force.

### 四季報数値の発行号別一括参照

`POST /private/shikiho/summary/query` は同じ専用Bearerと private,no-store を使う読取専用操作。`codes`（1～100件、正規化後重複不可）、`edition_date`（YYYY-MM-DD）、`limit`（1～50、既定20）、`offset`（既定0）を指定する。任意の `period_end_months`、`origins`、`metrics` で数値投影を絞る。配当明細には期間とoriginの絞り込みを適用し、metricsがDPSを含まない場合は空配列として返す。絞り込み後も元レコードの解決状態を維持する。

`release_id` 省略時は `shikiho/summary/<edition>/manifest.json`（最大4 KiB）で発行号のreleaseを解決。`shikiho/summary/<edition>/releases/<release_id>.json`（最大2 MiB）の実バイトSHA-256と発行号、source、parser_version、各レコードschemaを検証する。manifest・releaseの内容から別の発行号へのfallbackはしない。元記事本文は返さない。収録銘柄は `ok` のitem、選択したreleaseに含まれない銘柄は `not_saved` のitem。元レコードの `partial` / `unresolved` とデータ不在は区別する。収録範囲は市場全体の完全性を保証しない。

結果は要求順に最大limit件、UTF-8 JSON全体28 KiB以内。上限により少ない件数を返すことがある。`next_offset` がnullになるまで `release_id` と `query_fingerprint` を必ず指定して続行する。fingerprintは正規化済みcodes（順序維持）、edition_date、release_idとソートした各filter（未指定ならnull）のキー名順・UTF-8・空白なしJSONのSHA-256。offsetとlimitは含めない。同一queryのreleaseを固定し、途中から最新releaseに切り替えない。

`422` は入力・fingerprint不正（`X-Shikiho-Error: invalid_input`）。`404` はmanifestまたは明示指定releaseが未保存。manifest参照先のrelease欠落、hash/schema不一致、単一itemが応答上限を超える場合は503/invalid_dataで失敗し、欠損扱いにしない。その他の失敗分類は単体読取と同じ。受信JSONは認証後に16 KiB以内で読む。応答・診断のエラーは本文を含まない。金額の文字列はpoint/range/missing/unresolvedを区別し、売上・利益は百万円、EPS/DPSは円/株。株式分割基準、比較可能性、配当構成の不明状態を維持する。

### TDnet financial observation batch

`GET /private/tdnet/source-originals/{security_code}/{disclosure_id}/{record_sha256}/financial-observations/{extractor_version}`
returns exact saved `tdnet-financial-observation-batch-v1` bytes. The private
source key authorizes the request. The route pins the saved XBRL record first,
uses its content SHA-256 to construct the source batch key, and verifies that
the batch binds to the record, issuer, disclosure, original URL and version.
It returns `X-Content-SHA256`, `X-Source-Record-SHA256`, and private/no-store.
An absent record or batch returns 404. A mismatched/corrupt record or batch
returns 503. Both responses mean the source observation is unavailable.

For a sharded edition the unchanged manifest points to an immutable
`schema_version: 2` index under `releases/<release_id>.json`. Its full
SHA-256 is the release ID. The sorted nonoverlapping code groups resolve to
`shards/<sha256>.json`, each holding the existing v1 envelope with the same
edition and parser. The API checks the index hash, each accessed shard's
hash and exact code membership before serving values. An absent indexed
shard is invalid data. An unlisted code is `not_saved`. A page reads at
most two distinct shards and may continue earlier than its requested item
limit. The response remains schema v1 and the existing query fingerprint
works across continuation. Legacy single-object releases remain readable. The summary request has a
36-second aggregate storage deadline, including manifest and index reads.

### Shikiho summary financial-industry metrics (parser v2)

The existing query supports immutable parser v1 and v2 releases. V2 keeps the six common metrics and may return the distinct source metrics `operating_revenue` (営業収益), `ordinary_revenue` (経常収益), `net_business_profit` (業務純益), `net_insurance` (正味保険), `pretax_profit` (税前利益). An explicit metric filter accepts up to 11 names and returns `unresolved` when a requested measure was not stated in the release. An unfiltered v1 result retains its existing six metrics, and an unfiltered v2 result includes the available additional source metrics. Amounts are not substituted for a different financial measure.


### TDnet 財務観測完了証跡（private）

`GET /private/tdnet/source-originals/financial-day-completion/{day}/{eligibility_as_of}/{extractor_version}` は既存の非公開原本認証を使う。日別公開一覧と同じSHAに固定された選定・財務観測完了証跡を `{ "completion": {...}, "selection": {...} }` として返す。日付範囲は最大7暦日。no-store、本文SHAヘッダーを返す。不存在404、選定競合や公開一覧変更409、不整合・通信障害503。読取専用で、承認・登録・財務採用の作用はない。


## Cloud Run実行版の観測

通常の `/health` は従来どおり `{"status":"ok"}` を返す。
明示的な `x-health-center-runtime-probe: 1` がある場合だけ、同じAPIプロセスの
Python・連結OpenSSL・Expatを測り、構造化stdoutへ記録する。レスポンスに版や内部情報は足さない。
同じ測定ID・時刻を使い、Cloud RunのK_REVISION/K_SERVICEと、Cloud Buildでimageへ固定した
APP_SOURCE_COMMITを束縛する。識別情報が欠ける・版形式が不正・ログ書込に失敗する場合、
観測を確定せずhealth応答は変えない。環境変数一覧・資格情報・業務データは記録しない。

Health Centerはproviderの現在の通常traffic・Ready・digest・commitとログを照合し、
同じ計測の3項目がそろった場合だけ、その通常trafficの実行版未確認を解消する。
タグ付き検証revision、別Job、SBOM全体、CVEの非該当を保証する観測ではない。

### 銘柄別の統合株価

`GET /stock-prices/by-code/latest` は Private R2 の銘柄別最新版を返します。更新単位は銘柄と取引日です。統合株価 Bearer 認証が必要です。未確認銘柄は `price_status: not_verified` とし、価格と取引日は `null` です。銘柄ごとの `source` と、全銘柄版を識別する `snapshot_sha256` を返します。任意の `code` で抽出しても識別子は変わりません。欠落時は 404、保存先未設定時は 503、取得・検証失敗時は 502 です。
