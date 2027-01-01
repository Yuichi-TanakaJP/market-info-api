# market-info-api

market_info が生成した JSON を mini-tools に提供する薄い API レイヤー。

**上流**: [market_info](https://github.com/Yuichi-TanakaJP/market_info) — 日次バッチが JSON を生成し Cloudflare R2 に publish する  
**下流**: [mini-tools](https://github.com/Yuichi-TanakaJP/mini-tools) — この API を呼び出してチャート・テーブルを描画する

この API 自体はデータを持たず、R2 からの取得・TTL キャッシュ・エラー変換のみを担う。

---

## エンドポイント一覧

エンドポイントの詳細な仕様は **`/docs`（OpenAPI）** が一次情報源。  
404/502 の意味・更新単位・fallback 設計は [`docs/api-contract.md`](docs/api-contract.md) を参照。

| エンドポイント | 概要 |
|----------------|------|
| `GET /health` | ヘルスチェック |
| `GET /private/yutai/comparisons/receipts/{receipt_sha256}` | 認証付き・保存済み優待比較履歴receipt（digest固定） |
| `GET /private/yutai/comparisons/receipts/{receipt_sha256}/report` | receiptが参照するpending比較JSON。取得・採用・書込みなし |
| `GET /private/tdnet/dividend-sources/{security_code}` | 認証付き・銘柄別の保存済み配当source manifest |
| `GET /private/tdnet/source-originals/{security_code}/{disclosure_id}/{record_sha256}` | 認証付き・保存済み原本メタデータ |
| `GET /private/tdnet/source-originals/{security_code}/{disclosure_id}/references/{official_url_sha256}` | Resolve saved original metadata by exact official URL hash (authenticated) |
| `GET /private/tdnet/source-originals/{security_code}/{disclosure_id}/{record_sha256}/financial-observations/{extractor_version}` | Read a saved TDnet XBRL observation batch (authenticated) |
| 同経路 `/content` | SHA・長さ・magic照合済みZIP/PDF原本 |
| `GET /private/tdnet/dividend-sources/{security_code}/documents/{disclosure_id}/{artifact_sha256}` | manifestに含まれるexact-byte配当source artifact |
| `GET /ranking/manifest` | 株価ランキング manifest |
| `GET /ranking/{date}` | 指定日のランキング JSON |
| `GET /ranking/range?from={date}&to={date}` | 期間内のランキング JSON |
| `GET /ranking/search?from={date}&to={date}` | 期間内のランキング検索 |
| `GET /ranking-enriched/manifest` | enriched 株価ランキング manifest |
| `GET /ranking-enriched/{date}` | 指定日の enriched ランキング JSON |
| `GET /topix33/manifest` | TOPIX33 manifest |
| `GET /topix33/{date}` | 指定日の TOPIX33 JSON |
| `GET /topix33/range?from={date}&to={date}` | 期間内の TOPIX33 JSON |
| `GET /nikkei/manifest` | 日経寄与度 manifest |
| `GET /nikkei/{date}` | 指定日の日経寄与度 JSON |
| `GET /nikkei/range?from={date}&to={date}` | 期間内の日経寄与度 JSON |
| `GET /market-calendar/jpx-closed` | JPX 休場日カレンダー |
| `GET /market-calendar/us-closed` | US 休場日カレンダー |
| `GET /earnings-calendar/domestic/latest` | 国内決算カレンダー（全件） |
| `GET /earnings-calendar/domestic/manifest` | 国内決算カレンダー manifest |
| `GET /earnings-calendar/domestic/monthly/{year_month}` | 指定月の国内決算カレンダー |
| `GET /earnings-calendar/overseas/latest` | 海外決算カレンダー（全件） |
| `GET /earnings-calendar/overseas/manifest` | 海外決算カレンダー manifest |
| `GET /earnings-calendar/overseas/monthly/{year_month}` | 指定月の海外決算カレンダー |
| `GET /sbi/credit/latest` | SBI 信用データ（最新） |
| `GET /sbi/credit/monthly/{year_month}` | 指定月の SBI 信用データ |
| `GET /nikko/credit` | 日興証券 信用取引取扱銘柄一覧 |
| `GET /yutai/manifest` | 優待データ manifest |
| `GET /yutai/monthly/{year_month}` | 指定月の優待データ |
| `GET /yutai/launch-display/latest` | 優待ローンチ表示用データ（Bearer 認証必須・Private R2） |
| `GET /yutai/launch-display/manifest` | 優待ローンチ表示用 manifest（Bearer 認証必須・Private R2） |
| `GET /yutai/launch-display/monthly/{year_month}` | 指定月の優待ローンチ表示用データ（Bearer 認証必須・Private R2） |
| `GET /stock-prices/latest`, `GET /stock-prices/{trading_date}` | 統合株価（専用 Bearer 認証・Private R2） |
| `GET /stock-prices/by-code/latest` | 銘柄別の最新確認株価と取引日（統合株価 Bearer 認証） |
| `GET /yutai/stock-prices/latest` | 優待向け最新株価（Bearer 認証必須・Private R2） |
| `GET /stock-master/latest` | 銘柄マスター（最新） |
| `GET /reference/jpx-listed-companies/latest` | JPX上場銘柄の正規化済み最新スナップショット |
| `GET /reference/jpx-listed-companies/manifest` | JPX上場銘柄スナップショットmanifest |
| `GET /reference/jpx-listed-companies/{date}` | 指定基準日のJPX上場銘柄正規化スナップショット |
| `GET /us-ranking/manifest` | 米国株ランキング manifest |
| `GET /us-ranking/{date}` | 指定日の米国株ランキング JSON |
| `GET /market-rankings/market-cap/manifest` | 時価総額ランキング manifest |
| `GET /market-rankings/market-cap/monthly/{year_month}` | 指定月の時価総額ランキング |
| `GET /market-rankings/dividend-yield/manifest` | 配当利回りランキング manifest |
| `GET /market-rankings/dividend-yield/monthly/{year_month}` | 指定月の配当利回りランキング |
| `GET /investor-flow/latest` | 投資主体別売買動向（最新） |
| `GET /investor-flow/manifest` | 投資主体別売買動向 manifest |
| `GET /investor-flow/weeks/{start_date}/{end_date}` | 指定週の投資主体別売買動向 |
| `GET /investor-flow/analysis/latest` | 投資主体別売買動向の分析サマリー（最新） |
| `GET /investor-flow/analysis/manifest` | 投資主体別売買動向の分析 manifest |
| `GET /investor-flow/analysis/weeks/{start_date}/{end_date}` | 指定週の投資主体別売買動向の分析サマリー |
| `GET /edinet/document-list/latest` | EDINET 書類一覧（最新） |
| `GET /edinet/document-list/{date}` | 指定日の EDINET 書類一覧 |
| `GET /edinet/filing-index/v2/latest` | EDINET Filing Index v2（最新・完全metadata） |
| `GET /edinet/filing-index/v2/manifest` | Filing Index v2 の日付・digest manifest |
| `GET /edinet/filing-index/v2/{date}` | 指定日の Filing Index v2 |
| `GET /edinet/large-holding/v1/latest` | EDINET大量保有 compact v1（最新） |
| `GET /edinet/large-holding/v1/manifest` | 大量保有 compact v1 の日付・digest manifest |
| `GET /edinet/large-holding/v1/{date}` | 指定日の大量保有 compact v1 |
| `GET /tdnet/disclosures/latest` | TDNET 全適時開示一覧（最新） |
| `GET /tdnet/disclosures/{date}` | 指定日の TDNET 全適時開示一覧 |
| `GET /disclosure-events/latest` | 正規化済み開示イベント（最新） |
| `GET /disclosure-events/manifest` | 開示イベント日付一覧 |
| `GET /disclosure-events/{date}` | 指定日の正規化済み開示イベント |
| `GET /econ-calendar/weekly` | 今週の経済指標カレンダー |
| `GET /econ-calendar/weekly/meta` | 経済指標カレンダー更新メタ情報 |

### /private/shikiho

専用Bearerで既存保存済み観測の単体取得と発行号別数値投影を読む。

| エンドポイント | 概要 |
|----------------|------|
| `GET /private/shikiho/{code}` | 保存済み四季報の単体観測 |
| `POST /private/shikiho/summary/query` | 発行号・release固定の数値検索、絞り込みとページング |

### /references

テーマ性と業界特性の参照用 artifact。詳細は `/docs` を一次情報源とする。
GPT Actions では、必要な operation だけを allowlist して使う。

| エンドポイント | 概要 |
|----------------|------|
| `GET /references/policy-themes/manifest` | 現行 generation の manifest |
| `GET /references/policy-themes` | 政策テーマ一覧（cursor / limit 対応） |
| `GET /references/policy-themes/{field_id}` | 政策テーマ1件の詳細 |
| `GET /references/industries` | 業界分析一覧（cursor / limit 対応） |
| `GET /references/industries/{industry_id}` | 業界分析1件の詳細 |

HTTP cache-control は短い mutable（`max-age=300`）で、`/references` の policy / industry index と detail は current generation 参照。

---

## 起動方法

```bash
python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\python -m pip install -r requirements-dev.lock
# macOS / Linux
# .venv/bin/python -m pip install -r requirements-dev.lock
uvicorn app.main:app --reload
```

起動後、`http://localhost:8000/docs` で OpenAPI UI が確認できる。

### 依存関係の更新

`pyproject.toml` が直接依存関係の入力、`requirements.lock` がLinux本番実行用、
`requirements-dev.lock` が開発・CI用の固定結果です。`requirements.lock` はCloud Runと同じ
Python 3.11/Linux環境で更新し、`requirements-dev.lock` はWindowsでも更新できます。
更新後はテストして2つのlockファイルをコミットします。Cloud Runで使うLinux専用依存
（uvloop）の行は、Windows上で更新した場合も削除しないでください。

```bash
python -m pip install -r requirements-dev.lock
python -m piptools compile --strip-extras pyproject.toml --output-file requirements.lock
python -m piptools compile --strip-extras --extra dev pyproject.toml --output-file requirements-dev.lock
```

ベースイメージの更新時は、`Dockerfile` のPythonイメージダイジェストも同じ変更で更新します。

---

## 必須環境変数

| 変数名 | 必須 | 説明 |
|--------|------|------|
| `R2_PUBLIC_BASE_URL` | 必須 | Cloudflare R2 のパブリック URL（末尾スラッシュなし） |
| `MARKET_INFO_API_KEY` | 任意 | 将来の全体認証用予約値（現在は未使用） |
| `STOCK_PRICES_API_KEY` | 統合株価 API 使用時は必須 | 所有者のサーバー間認証用 Bearer token |
| `STOCK_PRICES_PRIVATE_{BUCKET,ENDPOINT,ACCESS_KEY_ID,SECRET_ACCESS_KEY,REGION}` | 同上（region は `auto` 固定） | 統合株価専用の Private R2 読み取り設定 |
| `YUTAI_STOCK_PRICES_API_KEY` | 優待 private API 使用時は必須 | mini-tools サーバーとの Bearer 認証キー |
| `YUTAI_STOCK_PRICES_PRIVATE_BUCKET` | 同上 | 優待 private JSON を保存した Private R2 bucket |
| `YUTAI_STOCK_PRICES_PRIVATE_ENDPOINT` | 同上 | R2 S3 API endpoint |
| `YUTAI_STOCK_PRICES_PRIVATE_ACCESS_KEY_ID` | 同上 | Private R2 読み取り用 access key |
| `YUTAI_STOCK_PRICES_PRIVATE_SECRET_ACCESS_KEY` | 同上 | Private R2 読み取り用 secret key |
| `YUTAI_STOCK_PRICES_PRIVATE_REGION` | 任意 | S3 region。既定値は `auto` |

`.env` ファイルを使う場合:

```env
R2_PUBLIC_BASE_URL=https://pub-xxxx.r2.dev
MARKET_INFO_API_KEY=
YUTAI_STOCK_PRICES_API_KEY=
YUTAI_STOCK_PRICES_PRIVATE_BUCKET=mini-tools-private
YUTAI_STOCK_PRICES_PRIVATE_ENDPOINT=https://<account-id>.r2.cloudflarestorage.com
YUTAI_STOCK_PRICES_PRIVATE_ACCESS_KEY_ID=
YUTAI_STOCK_PRICES_PRIVATE_SECRET_ACCESS_KEY=
YUTAI_STOCK_PRICES_PRIVATE_REGION=auto
```

---

## ローカル確認例

```bash
curl http://localhost:8000/health
curl http://localhost:8000/ranking/manifest
curl http://localhost:8000/ranking/2026-04-04
curl "http://localhost:8000/ranking/range?from=2026-04-01&to=2026-04-30"
curl http://localhost:8000/ranking-enriched/manifest
curl http://localhost:8000/market-calendar/jpx-closed
curl http://localhost:8000/market-calendar/us-closed
curl http://localhost:8000/investor-flow/latest
curl http://localhost:8000/investor-flow/analysis/latest
curl http://localhost:8000/edinet/filing-index/v2/manifest
curl http://localhost:8000/edinet/filing-index/v2/latest
curl http://localhost:8000/edinet/large-holding/v1/manifest
curl http://localhost:8000/edinet/large-holding/v1/latest
curl http://localhost:8000/stock-master/latest
curl -H "Authorization: Bearer $YUTAI_STOCK_PRICES_API_KEY" \
  http://localhost:8000/yutai/launch-display/latest
curl -H "Authorization: Bearer $YUTAI_STOCK_PRICES_API_KEY" \
  http://localhost:8000/yutai/stock-prices/latest
curl http://localhost:8000/references/policy-themes/manifest
curl "http://localhost:8000/references/policy-themes?limit=10"
curl "http://localhost:8000/references/policy-themes/1"
curl "http://localhost:8000/references/industries?limit=10"
curl "http://localhost:8000/references/industries/1"
```

`YUTAI_STOCK_PRICES_API_KEY` と R2 credentials はサーバーだけに設定する。mini-tools の
ブラウザーコードや公開環境変数へ渡してはならない。

---

## キャッシュ

| 種別 | TTL |
|------|-----|
| 可変データ（latest / manifest、下記例外を除く） | 6 時間 |
| TDNET関連のlatest / manifest 5経路 | ETagで毎回R2確認（304は本文再利用）・HTTP no-store |
| EDINET Filing Index v2（日付指定を含む） | 6 時間 |
| 不変データ（過去日次・月次・generation index / detail） | 24 時間 |

インプロセスキャッシュのため、デプロイ（再起動）でリセットされる。  
TTL 設計ルールの詳細は [`docs/api-contract.md`](docs/api-contract.md) を参照。

`/references` は manifest が 6 時間の server cache、generation index / detail が 24 時間の内部 cache、公開 HTTP は `max-age=300`。

Private inventory history: `GET /private/credit-inventory/history` extracts
explicit broker/codes/start/end requests with generation-pinned pagination.
`POST /private/credit-inventory/coverage` summarizes both brokers for up to 5000
requested codes and 31 inclusive observation days, using one generation and one
read of each selected monthly object.
Requires dedicated `CREDIT_HISTORY_API_KEY` and `CREDIT_HISTORY_PRIVATE_*`
storage settings; absent settings fail closed. Existing public credit endpoints
are unchanged. Implementation is not production/source-rights acceptance.
See [contract](docs/api-contract.md#private-credit-history).

Private配当sourceの設定は .env.example の DIVIDEND_SOURCE_API_KEY / DIVIDEND_SOURCE_PRIVATE_* を参照。未設定は503で拒否し、公開R2や別用途の認証へfallbackしない。保存済みデータのreadのみで、公式取得やCanonical書込は行わない。

### Private yutai comparison history

`YUTAI_COMPARISON_API_KEY` and `YUTAI_COMPARISON_PRIVATE_{BUCKET,ENDPOINT,ACCESS_KEY_ID,SECRET_ACCESS_KEY,REGION}` are dedicated settings. Missing auth/storage fails closed; no public/other-feature fallback. Use server-side credentials only. Provisioning and production deployment require separate approval.

Reviewed source-only Yutai V2: `GET /private/yutai/normalized/releases/{sha256}/records/{YYYY-MM}/{code}` (dedicated Bearer auth, private/no-store; 404=not saved).

### EDINETの非公開財務データ
`GET /private/edinet/financials/{doc_id}/{artifact_sha256}` は認証付きの版指定読取です。Market Infoが保存した会計期間付き財務JSONを返します。認証とR2接続の環境変数は、利用前に専用の読取権限へ設定します。


### TDnet 財務観測完了証跡（private）

`GET /private/tdnet/source-originals/financial-day-completion/{day}/{eligibility_as_of}/{extractor_version}` は既存の非公開原本認証を使う。日別公開一覧と同じSHAに固定された選定・財務観測完了証跡を `{ "completion": {...}, "selection": {...} }` として返す。日付範囲は最大7暦日。no-store、本文SHAヘッダーを返す。不存在404、選定競合や公開一覧変更409、不整合・通信障害503。読取専用で、承認・登録・財務採用の作用はない。
