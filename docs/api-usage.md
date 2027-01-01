# market-info-api 使い方

## ベース URL

```
https://market-info-api-619599800912.asia-northeast1.run.app
```

---

## エンドポイント一覧

### 経済指標カレンダー

```
GET /econ-calendar/weekly
→ {
    "as_of_date": "2026-04-29",
    "source": "sbi_week_daily+with_master",
    "week_start": "2026-04-27",
    "week_end": "2026-05-03",
    "calendar": [
      {
        "date": "2026-04-28",
        "weekday_jp": "火",
        "events": [
          {
            "time": "21:30",
            "area": "overseas",
            "country": "米国",
            "country_tag": "US",
            "indicator": "非農業部門雇用者数",
            "indicator_key": "US_NFP_REPORT",
            "display": "米雇用統計",
            "category": "employment",
            "impact": 5,
            "frequency": "月次",
            "previous": "15.1万人",
            "forecast": "17.0万人",
            "result": "17.7万人"
          }
        ]
      }
    ]
  }

GET /econ-calendar/weekly/meta
→ {
    "published_at": "2026-04-29T01:00:10Z",
    "source": "sbi_week_daily+with_master",
    "week_start": "2026-04-27",
    "week_end": "2026-05-03",
    "event_count": 48,
    "matched_count": 14,
    "unmatched_count": 34,
    "actuals_filled": 14,
    "unmatched_indicators": [...],
    "diff": {
      "skipped": false,
      "removed_count": 0,
      "added_count": 1,
      "actuals_updated_count": 3,
      ...
    }
  }
```

- 更新単位: 平日 1日1回（01:00 UTC）。**ポーリング不要**。
- `time` フィールドの timezone は JST。
- `result` が `null` の場合は未発表、文字列の場合は発表済み。
- `impact` は 1〜5 の整数（5 が最重要）。`null` の場合は重要度不明。

### ヘルスチェック

```
GET /health
→ {"status": "ok"}
```

### テーマ参照

`/references` はテーマ性と業界特性の参照用 API。OpenAPI `/docs` を正とし、GPT Actions では必要な 5 operation だけを allowlist する。

```bash
curl https://market-info-api-619599800912.asia-northeast1.run.app/references/policy-themes/manifest
curl "https://market-info-api-619599800912.asia-northeast1.run.app/references/policy-themes?limit=10"
curl "https://market-info-api-619599800912.asia-northeast1.run.app/references/policy-themes/1"
curl "https://market-info-api-619599800912.asia-northeast1.run.app/references/industries?limit=10"
curl "https://market-info-api-619599800912.asia-northeast1.run.app/references/industries/1"
```

- `policy-themes` の `limit` は 1〜17、`cursor` は前回レスポンスの `next_cursor`。
- `industries` の `limit` は 1〜13、`cursor` は同じ扱い。
- 無効な `cursor` や範囲外の path parameter は 422。
- current generation に object がない detail は 404。
- R2 取得失敗や response shape mismatch は 502。
- manifest は 6 時間の server cache、policy / industry の index と detail は generation-scoped key で 24 時間の内部 cache で扱う。HTTP cache-control は短い mutable（`max-age=300`）で、新しい generation は producer 側の publish 後に見える。
- serialized payload の運用目安は 40k 未満を通常、50k 以上で warning、60k 以上で failure。

### 株式ランキング

```
GET /ranking/manifest
→ {"dates": ["2026-03-27", ...], "latest": "2026-03-27"}

GET /ranking/{date}         # date: YYYY-MM-DD
→ {"date": "2026-03-27", "records": [...]}

GET /ranking/range?from=2026-03-01&to=2026-03-31
→ {
    "family": "ranking",
    "from": "2026-03-01",
    "to": "2026-03-31",
    "bucket": "day",
    "schema_version": "range-v1",
    "source_dates": ["2026-03-31", ...],
    "missing": [],
    "contains_latest": true,
    "items": [{"date": "2026-03-31", "records": [...]}]
  }

※ `/ranking/range`, `/nikkei/range`, `/topix33/range` は full payload を束ねるため、Phase 1 は最大 31 source dates まで。広い検索用途は `/ranking/search?period=90d` のような compact search endpoint を使う。

GET /ranking/search?from=2026-03-01&to=2026-03-31&code=7203
→ {
    "family": "ranking",
    "from": "2026-03-01",
    "to": "2026-03-31",
    "schema_version": "search-v1",
    "manifest_version": "...",
    "source_dates": ["2026-03-31", ...],
    "missing": [],
    "contains_latest": true,
    "query": {"q": null, "code": "7203", "market": null, "ranking": null},
    "items": [{"date": "2026-03-31", "code": "7203", "name": "..."}]
  }
```

### 株式ランキング enriched

```
GET /ranking-enriched/manifest
→ {"dates": ["2026-04-10", ...], "latest": "2026-04-10"}

GET /ranking-enriched/{date}         # date: YYYY-MM-DD
→ {
    "date": "2026-04-10",
    "records": [
      {
        "market": "プライム",
        "ranking": "値上がり率",
        "rank": 1,
        "name": "テスト",
        "code": "1234",
        "marketLabel": "東証プライム",
        "industry": "情報・通信業",
        "price": 1000.0,
        "time": "15:30",
        "change": 10.0,
        "changeRate": 1.0,
        "volume": 100000.0,
        "value": 100000000.0,
        "volumeSpikePct": null,
        "per": 12.3,
        "pbr": null,
        "tickCount": 123.0,
        "upCount": 80.0,
        "downCount": 40.0,
        "marketCapOkuYen": 4567.8,
        "dividendYieldPct": 2.1
      }
    ]
  }
```

### 日経寄与度

```
GET /nikkei/manifest
→ {"dates": [...], "latest_date": "2026-03-27", "generated_at": "..."}

GET /nikkei/{date}          # date: YYYY-MM-DD
→ {"date": "2026-03-27", "index": "nikkei225", "records": [...]}

GET /nikkei/range?from=2026-03-01&to=2026-03-31
→ {"family": "nikkei", "source_dates": [...], "missing": [], "items": [...]}
```

### TOPIX33

```
GET /topix33/manifest
→ {"dates": [...], "latest_date": "2026-04-01", "generated_at": "..."}

GET /topix33/{date}         # date: YYYY-MM-DD
→ {
    "date": "2026-04-01",
    "index": "topix33",
    "generated_at": "...",
    "summary": {"advancers": 20, "decliners": 12, "unchanged": 1},
    "top_positive": [...],
    "top_negative": [...],
    "sectors": [...]
  }

GET /topix33/range?from=2026-04-01&to=2026-04-30
→ {"family": "topix33", "source_dates": [...], "missing": [], "items": [...]}
```

### 株主優待

```
GET /yutai/manifest
→ {
    "latest_month": "2026-12",
    "latest_path": "2026-12.json",
    "months": [{"year": 2026, "month": 12, "path": "2026-12.json", "count": 233}, ...]
  }

GET /yutai/monthly/{year_month}    # year_month: YYYY-MM
→ {"year": 2026, "month": 12, "records": [...]}
```

### 優待ローンチ表示用データ（Private）

```http
GET /yutai/launch-display/latest
GET /yutai/launch-display/manifest
GET /yutai/launch-display/monthly/{year_month}
Authorization: Bearer <YUTAI_STOCK_PRICES_API_KEY>
```

```json
{
  "schema_version": 1,
  "artifact_type": "yutai_launch_display",
  "verification_mode": "verified_only",
  "source_artifact_type": "minkabu_candidate",
  "month": "2026-09",
  "record_count": 288,
  "candidate_record_count": 292,
  "unverified_candidate_count": 9,
  "counts": {
    "total": 288,
    "conditions_available": 42,
    "needs_normalization": 246,
    "auto_calculable": 33,
    "requires_user_valuation": 9,
    "excluded_from_initial_calculation": 0
  },
  "records": [
    {
      "month": "2026-09",
      "code": "1822",
      "company_name": "大豊建設",
      "nikko_watch_state": "crossable",
      "nikko_general_short": true,
      "nikko_available_shares": 600,
      "display_status": "conditions_available",
      "calculation_status": "auto_calculable",
      "programs": [
        {
          "program_id": "quo-card",
          "label": "QUOカード",
          "rights_months": [9],
          "effective_from": "2026-07-30",
          "effective_to": null,
          "tiers": []
        }
      ]
    }
  ]
}
```

Bearer token は mini-tools backend だけが付与する。ブラウザーからこの endpoint を
直接呼ばない。

### 優待向け最新株価（Private）

```http
GET /yutai/stock-prices/latest
Authorization: Bearer <YUTAI_STOCK_PRICES_API_KEY>
```

```json
{
  "schema_version": 1,
  "scope_month": "2026-07",
  "generated_at": "2026-07-20T06:05:04+00:00",
  "provider": "yahoo_finance_chart",
  "source_batch_dates": ["2026-07-19", "2026-07-20"],
  "record_count": 2,
  "success_count": 1,
  "records": [
    {
      "code": "1000",
      "target_months": ["2026-07"],
      "status": "ok",
      "price": 100.5,
      "price_date": "2026-07-17",
      "fetched_at": "2026-07-20T05:50:00+00:00",
      "error_code": null
    }
  ]
}
```

Bearer token は mini-tools backend だけが付与する。ブラウザーからこの endpoint を
直接呼ばない。

### 銘柄マスター

```
GET /stock-master/latest
→ [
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

`dividend_per_share` は推定値。

### 日興一般信用

```
GET /nikko/credit
→ {
    "date": "2026-04-04",
    "generated_at": "...",
    "record_count": 4243,
    "by_code": {
      "7203": {
        "institutional_buy": true,
        "institutional_short": true,
        "general_buy": true,
        "general_short": false,
        "available_shares": 10000
      }
    }
  }
```

### 株式ランキング（米国）

```
GET /us-ranking/manifest
→ {"dates": ["2026-04-28", ...], "latest": "2026-04-28"}

GET /us-ranking/{date}         # date: YYYY-MM-DD
→ {
    "date": "2026-04-28",
    "records": [
      {
        "exchange": "NYSE",
        "ranking": "volume",
        "rank": 1,
        "ticker": "NVDA",
        "listingExchange": "NASDAQ",
        "handlingFlag": null,
        "name": "エヌビディア",
        "nameEn": "NVIDIA Corp",
        "price": 875.4,
        "time": "16:00",
        "change": 12.3,
        "changeRate": 1.42,
        "volume": 45000000.0,
        "tradedValue": null,
        "per": null,
        "pbr": null
      }
    ]
  }
```

### SBI 信用

```
GET /sbi/credit/latest
→ {
    "date": "2026-04-25",
    "generated_at": "...",
    "record_count": 1234,
    "by_code": {
      "1234": {
        "position_status": "可能",
        "unit_upper_limit": "3000",
        "is_hyper": false,
        "is_daily": true,
        "is_short": false,
        "is_long": true
      }
    }
  }

GET /sbi/credit/monthly/{year_month}    # year_month: YYYY-MM
→ （same shape as /sbi/credit/latest）
```

### 決算カレンダー

```
GET /earnings-calendar/overseas/latest
→ {
    "as_of_date": "2026-04-28",
    "calendar": [
      {
        "date": "2026-04-29",
        "count": 3,
        "detail_status": "full",
        "items": [
          {
            "event_id": "EV001",
            "local_time": "16:00",
            "ticker": "AAPL",
            "stock_name": "Apple Inc",
            "exchange_code": "NASDAQ",
            "fiscal_term": "2026Q1",
            "fiscal_term_name": "2026年第1四半期",
            "sch_flg": "1",
            "country_code": "US"
          }
        ]
      }
    ]
  }

GET /earnings-calendar/overseas/manifest
→ {
    "as_of_date": "2026-04-28",
    "current_window": {"from": "2026-04-01", "to": "2026-06-30"},
    "months": [{"id": "2026-04", "year": 2026, "month": 4, "path": "monthly/2026-04.json", "partial": false, "bucket": "current"}, ...]
  }

GET /earnings-calendar/overseas/monthly/{year_month}    # year_month: YYYY-MM
→ （same shape as /earnings-calendar/overseas/latest）

GET /earnings-calendar/domestic/latest
→ {
    "as_of_date": "2026-04-28",
    "calendar": [
      {
        "date": "2026-04-29",
        "count": 5,
        "detail_status": "full",
        "items": [
          {
            "event_id": "EV002",
            "time": "15:30",
            "code": "7203",
            "name": "トヨタ自動車",
            "market": "プライム",
            "announcement_type": "本決算",
            "publish_status": "確定",
            "progress_status": "発表済"
          }
        ]
      }
    ]
  }

GET /earnings-calendar/domestic/manifest
→ （same shape as overseas manifest）

GET /earnings-calendar/domestic/monthly/{year_month}    # year_month: YYYY-MM
→ （same shape as /earnings-calendar/domestic/latest）
```

### マーケットランキング

```
GET /market-rankings/market-cap/manifest
→ {"latest": "2026-04", "months": ["2026-04", ...], "generatedAt": "..."}

GET /market-rankings/market-cap/monthly/{year_month}    # year_month: YYYY-MM
→ {
    "month": "2026-04",
    "generatedAt": "2026-04-30T01:00:00Z",
    "markets": {
      "prime": {
        "date": "2026-04-30",
        "records": [
          {
            "rank": 1,
            "code": "7203",
            "name": "トヨタ自動車",
            "industry": "輸送用機器",
            "marketCapOkuYen": 350000.0,
            "price": 2800.0,
            "priceTime": "2026-04-30T15:30:00",
            "changeAmount": 30.0,
            "changeRate": 1.08,
            "dividendYieldPct": null
          }
        ]
      },
      "standard": {"date": "2026-04-30", "records": [...]},
      "growth": {"date": "2026-04-30", "records": [...]}
    }
  }

GET /market-rankings/dividend-yield/manifest
→ （same shape as market-cap manifest）

GET /market-rankings/dividend-yield/monthly/{year_month}    # year_month: YYYY-MM
→ （same shape as market-cap monthly）
```

### 投資主体別売買動向

```
GET /investor-flow/latest
→ {
    "data_source": "JPX",
    "source_url": "https://www.jpx.co.jp/markets/statistics-equities/investor-type/...",
    "source_file": "stock_val_1_260522.xls",
    "week_label_raw": "2026年5月第3週（5/18 - 5/22）",
    "start_date": "2026-05-18",
    "end_date": "2026-05-22",
    "market_scope": "二市場",
    "unit": "thousand_yen",
    "generated_at_jst": "2026-05-28T16:00:00+09:00",
    "records": [
      {
        "row_index": 1,
        "category": "海外投資家",
        "sell_thousand_yen": 50000000,
        "share_sell_pct": null,
        "buy_thousand_yen": 48000000,
        "share_buy_pct": null,
        "diff_thousand_yen": -2000000,
        "sell_yen": 50000000000,
        "buy_yen": 48000000000,
        "diff_yen": -2000000000
      }
    ]
  }

GET /investor-flow/manifest
→ {
    "data_source": "JPX",
    "latest": {"start_date": "2026-05-18", "end_date": "2026-05-22", "path": "investor_flow_2026-05-18_to_2026-05-22.json"},
    "weeks": [{"start_date": "2026-05-18", "end_date": "2026-05-22", "path": "investor_flow_2026-05-18_to_2026-05-22.json"}],
    "generated_at_jst": "2026-05-28T16:00:00+09:00"
  }

GET /investor-flow/weeks/{start_date}/{end_date}    # start_date/end_date: YYYY-MM-DD
→ （same shape as /investor-flow/latest）
```

### 投資主体別売買動向 分析サマリー

```
GET /investor-flow/analysis/latest
→ {
    "schema_version": "investor-flow-analysis-v1",
    "data_source": "JPX",
    "analysis_scope": "weekly_investor_flow",
    "start_date": "2026-05-18",
    "end_date": "2026-05-22",
    "previous_start_date": "2026-05-11",
    "previous_end_date": "2026-05-15",
    "generated_at_jst": "2026-05-31T12:00:00+09:00",
    "source_snapshot_path": "investor_flow_2026-05-18_to_2026-05-22.json",
    "lookback_weeks": 13,
    "summary": {
      "largest_net_buy": {"category": "海外投資家", "diff_yen": 450000000000},
      "largest_net_sell": {"category": "自己計", "diff_yen": -290000000000}
    },
    "buy_composition": [
      {
        "group": "commission",
        "denominator_category": "委託計",
        "category": "海外投資家",
        "parent_category": "委託計",
        "amount_yen": 350000000000,
        "share_pct": 68.6275,
        "level": 1,
        "is_top_level": true
      }
    ],
    "sell_composition": [...],
    "net_ranking": [...],
    "reversals": [...],
    "streaks": [...],
    "major_flows": [...]
  }

GET /investor-flow/analysis/manifest
→ {
    "data_source": "JPX",
    "schema_version": "investor-flow-analysis-v1",
    "latest": {"start_date": "2026-05-18", "end_date": "2026-05-22", "path": "investor_flow_analysis_2026-05-18_to_2026-05-22.json"},
    "weeks": [{"start_date": "2026-05-18", "end_date": "2026-05-22", "path": "investor_flow_analysis_2026-05-18_to_2026-05-22.json"}],
    "generated_at_jst": "2026-05-31T12:00:00+09:00"
  }

GET /investor-flow/analysis/weeks/{start_date}/{end_date}    # start_date/end_date: YYYY-MM-DD
→ （same shape as /investor-flow/analysis/latest）
```

API は分析計算を行わず、market_info が publish した `investor-flow-analysis/*` JSON を返す。

### EDINET書類一覧

```
GET /edinet/document-list/latest
→ {
    "as_of_date": "2026-04-28",
    "total_count": 42,
    "items": [
      {
        "doc_id": "S100XXXX",
        "submit_datetime": "2026-04-28T09:00:00",
        "edinet_code": "E12345",
        "sec_code": "72030",
        "filer_name": "トヨタ自動車株式会社",
        "doc_type_code": "120",
        "doc_description": "有価証券報告書",
        "has_xbrl": true,
        "has_pdf": true,
        "has_csv": false
      }
    ]
  }

GET /edinet/document-list/{date}    # date: YYYY-MM-DD
→ （same shape as /edinet/document-list/latest）
```

### EDINET Filing Index v2

書類ブラウザ用の compact `document-list` とは別に、提出者・発行会社・対象会社・
親書類・取下げ/修正/開示状態まで保持する downstream handoff。

```
GET /edinet/filing-index/v2/latest
GET /edinet/filing-index/v2/{date}    # date: YYYY-MM-DD
→ {
    "schema_version": "edinet-filing-index-v2",
    "as_of_date": "2026-09-20",
    "generated_at": "2026-09-20T06:32:00Z",
    "source_process_datetime": "2026-09-20 15:31",
    "total_count": 1,
    "items": [
      {
        "source_seq_number": 7,
        "doc_id": "S100TEST",
        "edinet_code": "E10001",
        "sec_code": "12340",
        "jcn": "6000012010023",
        "filer_name": "テスト提出者株式会社",
        "fund_code": null,
        "ordinance_code": "010",
        "form_code": "030000",
        "doc_type_code": "350",
        "period_start": null,
        "period_end": null,
        "submit_datetime": "2026-09-20 15:30",
        "doc_description": "大量保有報告書",
        "issuer_edinet_code": "E20002",
        "subject_edinet_code": null,
        "subsidiary_edinet_code": null,
        "current_report_reason": null,
        "parent_doc_id": null,
        "operation_datetime": null,
        "withdrawal_status": "0",
        "doc_info_edit_status": "0",
        "disclosure_status": "0",
        "has_xbrl": true,
        "has_pdf": true,
        "has_attachment": false,
        "has_english_document": false,
        "has_csv": false,
        "legal_status": "1"
      }
    ]
  }

GET /edinet/filing-index/v2/manifest
→ {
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

Filing Index v2 は過去日もEDINET側の取下げ・情報修正等で更新され得るため、
日付指定も6時間の可変cache。manifestの同一日付 `content_sha256` 変化をsource revisionとして扱い、`artifact_sha256` は実ファイル整合性に使う。

### EDINET Large Holding compact v1

Stock Notes Ownership向けのprivacy-minimized handoff。

```
GET /edinet/large-holding/v1/latest
GET /edinet/large-holding/v1/{date}
→ {
    "schema_version": "edinet-large-holding-compact-v1",
    "source_date": "2026-09-20",
    "filing_index_content_sha256": "...",
    "item_count": 1,
    "items": [
      {
        "doc_id": "S100TEST",
        "filing_kind": "change_report",
        "filer_security_code": "99990",
        "issuer": {
          "edinet_code": "E20002",
          "security_code": "1234",
          "name": "対象株式会社"
        },
        "report": {
          "filing_requirement_date": "2026-09-18",
          "filing_date": "2026-09-20",
          "change_reason": "保有割合の変更"
        },
        "holders": [
          {
            "role": "filer",
            "display_name": "提出者株式会社",
            "holding_ratio_pct": 6.0,
            "previous_holding_ratio_pct": 4.8,
            "purpose_of_holding": "純投資"
          }
        ],
        "aggregate": {
          "holding_ratio_pct": 6.0,
          "previous_holding_ratio_pct": 4.8
        }
      }
    ]
  }

GET /edinet/large-holding/v1/manifest
→ {
    "schema_version": "edinet-large-holding-compact-manifest-v1",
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

`filer_security_code` は提出者証券コードであり、対象会社のSecurity identityではない。
対象会社は `issuer.security_code` / `issuer.edinet_code` を使う。
Raw XBRL/PDF、住所/DOB/電話、60日売買・重要契約のraw TextBlockはcompact payloadに含めない。

### TDNET 全適時開示一覧

```
GET /tdnet/disclosures/latest
→ {
    "target_date": "2026-05-09",
    "source": "tdnet_timely_disclosure_list",
    "total_count": 2,
    "items": [
      {
        "disclosure_date": "2026-05-09",
        "disclosure_time": "15:00",
        "security_code": "12340",
        "company_name": "サンプル株式会社",
        "title": "2026年3月期 決算短信〔日本基準〕（連結）",
        "disclosure_category": "決算短信",
        "pdf_url": "https://www.release.tdnet.info/inbs/140120260509555001.pdf",
        "xbrl_url": "https://www.release.tdnet.info/inbs/xbrl/140120260509555001.zip",
        "html_url": "",
        "has_pdf": true,
        "has_xbrl": true,
        "has_html": false,
        "is_financial_related": true,
        "is_earnings_release": true,
        "is_correction": false,
        "fetched_at": "2026-05-09T12:00:00+09:00"
      }
    ]
  }

GET /tdnet/disclosures/{date}    # date: YYYY-MM-DD
→ （same shape as /tdnet/disclosures/latest）
```

## Disclosure events

```bash
curl "$MARKET_INFO_API_BASE_URL/disclosure-events/latest"
curl "$MARKET_INFO_API_BASE_URL/disclosure-events/manifest"
curl "$MARKET_INFO_API_BASE_URL/disclosure-events/2026-06-12"
```

`latest` と日付指定は同じレスポンス形式を返す。

```json
{
  "schema_version": "disclosure-events-v1",
  "target_date": "2026-06-12",
  "generated_at": "2026-06-12T22:00:00+09:00",
  "total_count": 1,
  "items": [
    {
      "event_id": "tdnet-aaaaaaaaaaaaaaaaaaaa",
      "source": "tdnet",
      "event_type": "yutai_end",
      "audience": "all",
      "priority": "high",
      "needs_review": false,
      "disclosure_date": "2026-06-12",
      "disclosure_time": "15:30",
      "security_code": "12340",
      "company_name": "サンプル",
      "title": "株主優待制度の廃止に関するお知らせ",
      "disclosure_category": "株式制度/優待",
      "source_url": "https://example.com/a.pdf",
      "pdf_url": "https://example.com/a.pdf",
      "html_url": "",
      "xbrl_url": ""
    }
  ]
}
```

manifest:

```json
{
  "schema_version": "disclosure-events-manifest-v1",
  "generated_at": "2026-06-12T22:00:00+09:00",
  "latest": "2026-06-12",
  "dates": ["2026-06-11", "2026-06-12"]
}
```

`audience=all` は全銘柄対象の優待変更、`audience=personal` はクライアント側で
保有・ウォッチコードと照合するイベントを表す。APIへ個人の銘柄コードは送らない。

Cache headers:

- `GET /disclosure-events/{date}`:
  `Cache-Control: public, max-age=31536000, immutable`
- `GET /disclosure-events/manifest` and `GET /disclosure-events/latest`:
  `Cache-Control: no-store`

日付別レスポンスは不変のため、ブラウザやCDNが長期再利用できる。manifestは短期確認し、
新しく追加された日付だけを取得する。

PDF / HTML / XBRL は再ホストせず、TDNET 原文 URL を返す。

### JPX休場日

```
GET /market-calendar/jpx-closed
→ {
    "as_of_date": "2026-04-05",
    "from": "2026-01-01",
    "to": "2027-12-31",
    "days": [
      {"date": "2026-01-01", "market_closed": true, "label": "元日"}
    ]
  }
```

### US休場日

```
GET /market-calendar/us-closed
→ {
    "as_of_date": "2026-04-08",
    "from": "2026-01-01",
    "to": "2027-12-31",
    "days": [
      {"date": "2026-01-01", "market_closed": true, "label": "New Year's Day"}
    ]
  }
```

---

## キャッシュ

| 種別 | TTL | 対象の例 |
|------|-----|---------|
| TDNET関連のlatest / manifest | ETag条件付き確認・HTTP no-store | `/tdnet/disclosures/latest`, `/tdnet/router-events/latest`, `/tdnet/router-events/manifest`, `/disclosure-events/latest`, `/disclosure-events/manifest` |
| manifest / latest 系（例外を除く） | 6時間 | `/econ-calendar/weekly`, `*/manifest`, `*/latest` |
| 投資部門別 raw/analysis latest・manifest | 30秒 | HTTP no-store、R2再検証 |
| EDINET Filing Index v2 | 6時間 | `/edinet/filing-index/v2/{date}` を含む |
| EDINET Large Holding compact v1 | 6時間 | `/edinet/large-holding/v1/{date}` を含む |
| 不変の日次・月次データ | 24時間 | その他の `*/YYYY-MM-DD`, `*/monthly/YYYY-MM` |

## 関連環境変数

| 変数名 | 用途 |
|------|------|
| `R2_PUBLIC_BASE_URL` | 公開 JSON の取得元ベース URL |
| `YUTAI_STOCK_PRICES_API_KEY` | 優待 private endpoint のサーバー間 Bearer token |
| `YUTAI_STOCK_PRICES_PRIVATE_BUCKET` | Private R2 bucket 名 |
| `YUTAI_STOCK_PRICES_PRIVATE_ENDPOINT` | Private R2 S3 API endpoint |
| `YUTAI_STOCK_PRICES_PRIVATE_ACCESS_KEY_ID` | Private R2 読み取り用 access key |
| `YUTAI_STOCK_PRICES_PRIVATE_SECRET_ACCESS_KEY` | Private R2 読み取り用 secret key |
| `YUTAI_STOCK_PRICES_PRIVATE_REGION` | S3 region（既定: `auto`） |

---

## 動作確認コマンド

```bash
curl https://market-info-api-619599800912.asia-northeast1.run.app/health
curl https://market-info-api-619599800912.asia-northeast1.run.app/ranking/manifest
curl https://market-info-api-619599800912.asia-northeast1.run.app/ranking/2026-03-27
curl "https://market-info-api-619599800912.asia-northeast1.run.app/ranking/range?from=2026-03-01&to=2026-03-31"
curl "https://market-info-api-619599800912.asia-northeast1.run.app/ranking/search?from=2026-03-01&to=2026-03-31&code=7203"
curl https://market-info-api-619599800912.asia-northeast1.run.app/ranking-enriched/manifest
curl https://market-info-api-619599800912.asia-northeast1.run.app/nikkei/manifest
curl https://market-info-api-619599800912.asia-northeast1.run.app/nikkei/2026-03-27
curl "https://market-info-api-619599800912.asia-northeast1.run.app/nikkei/range?from=2026-03-01&to=2026-03-31"
curl https://market-info-api-619599800912.asia-northeast1.run.app/topix33/manifest
curl https://market-info-api-619599800912.asia-northeast1.run.app/topix33/2026-04-01
curl "https://market-info-api-619599800912.asia-northeast1.run.app/topix33/range?from=2026-04-01&to=2026-04-30"
curl https://market-info-api-619599800912.asia-northeast1.run.app/yutai/manifest
curl https://market-info-api-619599800912.asia-northeast1.run.app/yutai/monthly/2026-12
curl -H "Authorization: Bearer $YUTAI_STOCK_PRICES_API_KEY" \
  https://market-info-api-619599800912.asia-northeast1.run.app/yutai/stock-prices/latest
curl https://market-info-api-619599800912.asia-northeast1.run.app/stock-master/latest
curl https://market-info-api-619599800912.asia-northeast1.run.app/nikko/credit
curl https://market-info-api-619599800912.asia-northeast1.run.app/market-calendar/jpx-closed
curl https://market-info-api-619599800912.asia-northeast1.run.app/market-calendar/us-closed
curl https://market-info-api-619599800912.asia-northeast1.run.app/us-ranking/manifest
curl https://market-info-api-619599800912.asia-northeast1.run.app/sbi/credit/latest
curl https://market-info-api-619599800912.asia-northeast1.run.app/earnings-calendar/domestic/manifest
curl https://market-info-api-619599800912.asia-northeast1.run.app/earnings-calendar/overseas/manifest
curl https://market-info-api-619599800912.asia-northeast1.run.app/market-rankings/market-cap/manifest
curl https://market-info-api-619599800912.asia-northeast1.run.app/market-rankings/dividend-yield/manifest
curl https://market-info-api-619599800912.asia-northeast1.run.app/investor-flow/latest
curl https://market-info-api-619599800912.asia-northeast1.run.app/investor-flow/manifest
curl https://market-info-api-619599800912.asia-northeast1.run.app/investor-flow/analysis/latest
curl https://market-info-api-619599800912.asia-northeast1.run.app/investor-flow/analysis/manifest
curl https://market-info-api-619599800912.asia-northeast1.run.app/edinet/document-list/latest
curl https://market-info-api-619599800912.asia-northeast1.run.app/edinet/filing-index/v2/manifest
curl https://market-info-api-619599800912.asia-northeast1.run.app/edinet/filing-index/v2/latest
curl https://market-info-api-619599800912.asia-northeast1.run.app/tdnet/disclosures/latest
```

`/market-calendar/jpx-closed` は `market_closed/jpx_market_closed_latest.json` を固定参照する。
`/market-calendar/us-closed` は `market_closed/us_market_closed_latest.json` を固定参照する。

---

## OpenAPI ドキュメント

```
https://market-info-api-619599800912.asia-northeast1.run.app/docs
```

## Domestic source-date metadata

Use the existing `/ranking/manifest`, `/nikkei/manifest`, `/topix33/manifest` then dated endpoints. Example addition to a day payload (original records/summary remain unchanged):

```json
{"observation":{"snapshot_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","source":"naito_sector","market_date":null,"date_basis":"unknown","source_observed_at":null,"collected_at":"2026-10-20T00:50:00Z","generated_at":"2026-10-20T00:51:00Z","input_sha256":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}}
```

`null` source date is an expected supported state. Show save date, collection time and generation time separately. Read `latest_market_observation` only as the latest confirmed market date, never as confirmation of another acquisition.

国内ランキング/TOPIX33/寄与度: manifestは30秒、日次本文は不変snapshot単位24時間。date URL自体は可変なのでHTTP no-store。TDNET可変5経路は後述の毎回再確認を使い、それ以外の6時間TTLは従来どおり。


### 投資部門別売買の公開更新

`/investor-flow/latest`, `/investor-flow/manifest`, `/investor-flow/analysis/latest`, `/investor-flow/analysis/manifest` はAPI内TTL30秒、HTTP no-store。R2への取得はno-cacheで再検証する。週指定snapshotの24時間TTLは維持する。失敗した再検証を古い値による成功に置き換えない。画面の60秒確認と合わせ、通常の公開完了から約90秒＋通信時間以内を更新目標とする（SLA実測ではない）。APIの再配備を通常更新の手順にしない。

優待株価 `/yutai/stock-prices/latest` のAPI内TTLは30秒。認証とprivate, no-storeは維持し、他の優待endpointのTTLは変更しない。


### TDNETの公開更新と取得確認

TDNET可変5経路は無検証のTTL待機を行わず、毎回R2へのGETに `Cache-Control: no-cache` を指定する。ETagと本文があれば `If-None-Match` を送り、304では保持本文を再利用、200で変更時だけ本文とETagを置換する。API応答には `Cache-Control: no-store` を付ける。公開がR2へ反映された後の次のAPI要求で新しい内容を取得する。API再配備や利用者の強制再読み込みによるcache破棄は不要。既に描画済みの画面へのpush通知を追加する仕様ではない。

日付指定3経路は既存の24時間不変cacheを維持。正常取得後に上流404/5xx/timeout/不正JSONとなった場合も、古いlatest/manifestへfallbackせず既存のHTTPエラー契約で返す。回復後の次の要求で再取得する。

検証手順と採用理由は [API Contract: TDNET可変データ](api-contract.md#tdnet可変データの鮮度と確認手順) を参照。

ETag/本文はプロセス内に合計8MiBのLRU上限で保持する。ETagなし・不正・本文が上限超過・eviction後は無条件GETする。304なのに本文がない/ETag矛盾の場合はエラー、取得失敗時は該当保持本文を破棄し、次回は無条件GETする。APIクライアントへは304を透過せず、上流確認済み本文を通常の200/JSONとして返す。

非ASCII ETagは条件付き取得へ転送せず、次回も無条件GETする。NaN/Infinity等の非標準JSON数値は拒否して保持entryを破棄する。

## Private daily credit inventory

```sh
curl --get "$API_BASE/private/credit-inventory/history" \
  --header "Authorization: Bearer $CREDIT_HISTORY_API_KEY" \
  --data-urlencode 'broker=smbc_nikko' --data-urlencode 'codes=2730,367A' \
  --data-urlencode 'start=2026-09-01' --data-urlencode 'end=2026-09-30'
```

Repeat the identical request with `cursor=<next_cursor>` until `complete=true`
and `next_cursor=null`. Never treat an intermediate page as all observations.
The JSON envelope has schema=`credit-inventory-history-page-v1`, generation,
broker,codes,start,end,page_month,observations,missing_months,complete,next_cursor,
live_executability_confirmed=false. Each observation contains code,observed_date,
observed_at (+09:00),source_sha256,source_snapshot_id,
collection_completeness=not_attested and source-native record (or null for a
missing code). Example Nikko record quantity is available_shares=0 with raw="0";
quantity null means unknown. SBI records keep position status/product flags and
raw upper limit independently; available_shares stays null.

Bounds: at most20 unique codes,367 inclusive dates,one source month and100 rows
or256KiB per response. Missing days are absent; missing_months identifies months
with no shared artifact. `complete` never attests full source collection.
Cache: private,no-store; no monthly body cache. Authentication, private-bucket
configuration and live source rights must be verified before rollout. See the
private-history contract and `/docs` response models for full field definitions.

For monthly quality or cohort coverage, use the compact, generation-bound endpoint:

```sh
curl --request POST "$API_BASE/private/credit-inventory/coverage" \
  --header "Authorization: Bearer $CREDIT_HISTORY_API_KEY" \
  --header 'Content-Type: application/json' \
  --data '{"codes":["2730"],"start":"2026-09-01","end":"2026-09-30"}'
```

Synthetic response example:

```json
{
  "schema": "credit-inventory-coverage-v1",
  "generation": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "codes": ["2730"],
  "start": "2026-09-01",
  "end": "2026-09-30",
  "collection_completeness": "not_attested",
  "live_executability_confirmed": false,
  "brokers": [
    {"broker":"smbc_nikko","status":"ok","missing_months":[],
     "snapshot_dates":["2026-09-01"],"latest_observed_at":"2026-09-01T09:00:00+09:00",
     "stocks":[{"code":"2730","source_row_count":1,
       "latest_record":{"available_shares":0,"general_short":true,
         "has_exchange_regulation":false,"has_internal_regulation":false}}]},
    {"broker":"sbi","status":"upstream_unavailable","missing_months":[],
     "snapshot_dates":[],"latest_observed_at":null,"stocks":[]}
  ]
}
```

Successful SBI `latest_record` has `position_status`, `is_short`, `is_long`.
The response uses the same authentication, no-store, and generation rules as
history. The limit is 5000 distinct codes and 31 inclusive calendar days with
128KiB request and 4MiB response bounds. Inspect each broker's status before
interpreting its counters; `upstream_unavailable` and source absence are distinct.

## 保存済み配当sourceを銘柄指定で読む

Stock Notesバックエンド専用Bearerでmanifestを取得し、各entryのID/SHAで
artifactを別途取得する。例の銘柄1234はsynthetic例で、本番保存済みとは限らない。

```bash
curl --fail -H "Authorization: Bearer $DIVIDEND_SOURCE_API_KEY" \
  "$BASE_URL/private/tdnet/dividend-sources/1234"
curl --fail -H "Authorization: Bearer $DIVIDEND_SOURCE_API_KEY" \
  "$BASE_URL/private/tdnet/dividend-sources/1234/documents/$DISCLOSURE_ID/$ARTIFACT_SHA256"
```

Manifestのshape（source hash・artifact hashはそれぞれ実際の64桁SHA）：

```json
{
  "schema": "tdnet-dividend-private-manifest-v1",
  "security_code": "1234",
  "entries": [{
    "disclosure_id": "140120261007123456",
    "disclosure_date": "2026-10-07",
    "artifact_sha256": "<exact artifact SHA-256>",
    "artifact_bytes": 12345,
    "extraction_status": "partial",
    "source_input_sha256": ["<raw source SHA-256>"]
  }]
}
```

レスポンスbodyは保存時のexact JSON bytes。`X-Content-SHA256`と照合し、
artifactはmanifest entryのSHA/byte数とも照合して既存strict consumerへ渡す。
private,no-store、サーバー保持cacheなし。未保存銘柄は404、未設定・破損等は503。
periodやCanonical配当値を推定せず、partialをそのまま扱う。

## Private yutai comparison history

Use a producer-provided receipt digest; there is no list/current or acquisition-triggering endpoint. Keep the bearer token on the backend.

```bash
curl -H "Authorization: Bearer $YUTAI_COMPARISON_API_KEY" \
  "$BASE_URL/private/yutai/comparisons/receipts/$RECEIPT_SHA256"
curl -H "Authorization: Bearer $YUTAI_COMPARISON_API_KEY" \
  "$BASE_URL/private/yutai/comparisons/receipts/$RECEIPT_SHA256/report"
```

Receipt shape (digest/byte values depend on the exact saved JSON):

```json
{"schema_version":"yutai-comparison-history-receipt-v1","mode":"pending_comparison_history","report_key":"yutai/source-audit/v1/comparisons/objects/<sha256>.json","report_sha256":"<sha256>","report_bytes":25548,"jpx_sha256":"<sha256>","generated_at":"2026-11-08T08:05:20Z","universe_count":4444,"record_count":22,"unobserved_count":4422,"coverage":"partial","raw_retention":"not_uploaded_local_assets_required","assessment_updated":false}
```

Report uses `yutai-comparison-observations-v1` with `mode=local_pilot` and full `records` including code/status, old/new source references, extraction scope/version/digests, reason and pending review flags. `/docs` response schemas specify the full nullable shape. The regression fixture `tests/fixtures/yutai_comparison_real_shape_synthetic.json` preserves the actual producer artifact shape with synthetic values. Read errors never indicate no benefit. No production endpoint/configuration is implied merely by this source addition.

## Reviewed Yutai V2 source

`GET /private/yutai/normalized/releases/{sha256}/records/2027-03/1234` with `Authorization: Bearer <dedicated-key>`. Response: `schema_version=yutai-normalized-read-v1`, `release_sha256`, `month`, `code`, `record_sha256`, full V2 `record` (see OpenAPI). X-Content-SHA256 binds exact response bytes. Use explicit month/code; no local file/API acquisition fallback.

```sh
curl -H "Authorization: Bearer $YUTAI_NORMALIZED_API_KEY" "$API/private/yutai/normalized/releases/$RELEASE_SHA/records/2027-03/1234"
```

## 保存済みTDnet原本（Private）

```sh
curl -H "Authorization: Bearer $DIVIDEND_SOURCE_API_KEY" "$API/private/tdnet/source-originals/1234/140120261115123456/$RECORD_SHA256"
curl -H "Authorization: Bearer $DIVIDEND_SOURCE_API_KEY" "$API/private/tdnet/source-originals/1234/140120261115123456/$RECORD_SHA256/content" -o original.zip
```

応答例（合成例。digestは実際の原本から計算します）：

```json
{
  "schema_version": "tdnet-source-original-v1",
  "security_code": "1234",
  "disclosure_id": "140120261115123456",
  "disclosure_date": "2026-11-15",
  "source_kind": "xbrl_zip",
  "official_url": "https://www.release.tdnet.info/inbs/140120261115654321.zip",
  "retrieved_url": "https://www2.jpx.co.jp/disc/12340/140120261115654321.zip",
  "retrieved_at": "2026-11-15T12:00:00+09:00",
  "content_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
  "byte_length": 8,
  "media_type": "application/zip"
}
```

TTLはなし、private,no-store。code/id/SHAは利用者が明示指定します。contentはJSONではなく検証済みZIP/PDFバイナリです。


### Resolve a retained original from its official URL

Compute `OFFICIAL_URL_SHA256` as lowercase SHA-256 of the exact ASCII official URL from the candidate inventory (not the fallback retrieval URL). Then:

```sh
curl -H "Authorization: Bearer $DIVIDEND_SOURCE_API_KEY" "$API/private/tdnet/source-originals/1234/140120261115123456/references/$OFFICIAL_URL_SHA256"
```

The JSON response has the exact original metadata shape shown above. Its `X-Content-SHA256` response header is the record digest: use it as `RECORD_SHA256` in the existing metadata and `/content` URLs. Verify the body digest, issuer/disclosure and original URL before parsing. An absent reference returns 404 (pending collection, not no dividend); a reference whose committed metadata is missing or different returns 503. All successful/error responses are private/no-store. This operation never fetches a source document or modifies storage.


## TDnet訂正日の読取り

```bash
curl -i "$BASE_URL/tdnet/disclosures/2026-11-16"
# 訂正がある場合: Cache-Control: no-store
# Content-Location: /tdnet/disclosures/2026-11-16?revision=<release SHA256>
curl -i "$BASE_URL/tdnet/disclosures/2026-11-16?revision=<Content-LocationのSHA256>"
```

同じrevisionを`/disclosure-events/{date}`と`/tdnet/router-events/{date}`にも指定できる。
JSON本体は各エンドポイントの通常形式のまま。現在の公開indexにないrevisionは404。
修復中・照合失敗の503を「開示0件」と扱わず、後で再取得する。
訂正のない日付のcacheは従来通り。旧URLを既に保存するブラウザーのcache失効を保証しない。

### 版指定のEDINET財務JSON

認証済みのサーバーから、Producerの成果物参照にある生バイトのSHA-256を指定する。

~~~sh
curl -H "Authorization: Bearer ${EDINET_FINANCIAL_API_KEY}" \
  "${MARKET_INFO_API_URL}/private/edinet/financials/S100T65I/${ARTIFACT_SHA256}"
~~~

200はProducerの期間統合済みcompact JSONをそのまま返す。主な項目は schema_version、doc_id、filing_period_start、filing_period_end、fact_count、facts、type1_source_zip_sha256。X-Content-SHA256はレスポンスの生バイトに対応する。銘柄や会計年度から版を探す索引が必要な場合は、別途保存・配信契約を整備する。

## 統合株価（所有者向け）

`GET /stock-prices/by-code/latest` は統合株価用の Bearer 認証で、銘柄別の確認済み価格・取引日を返します。未確認銘柄の価格と取引日は `null` です。任意の `?code=1234` で一銘柄を指定できます。各行の `source` と版の `snapshot_sha256` を結果の出典として保存できます。

サーバーから専用の `STOCK_PRICES_API_KEY` を Bearer token として送ります。`code` は省略できます。
日付指定はその取引日の現行版を返します。同日中に更新されるため、どちらも `private, no-store` です。

```sh
curl -H "Authorization: Bearer $STOCK_PRICES_API_KEY" \
  "http://localhost:8000/stock-prices/latest?code=1234"
curl -H "Authorization: Bearer $STOCK_PRICES_API_KEY" \
  "http://localhost:8000/stock-prices/2026-11-27?code=1234"
```

```json
{
  "schema_version": 1,
  "trading_date": "2026-11-27",
  "revision": 2,
  "records": [{"code": "1234", "price_jpy": 175.5}]
}
```

`records: []` は保存済みスナップショットに指定コードが見つからない場合です。
404 はスナップショット未保存、502 は取得失敗または内容不正、503 はサーバー設定不足です。

### Read saved TDnet financial observations

Resolve the official URL reference to its pinned record digest, then supply the
extractor version. The JSON envelope carries `schema_version`, `observations`,
`issues` and the original record/content SHA-256.

```bash
curl -H "Authorization: Bearer $DIVIDEND_SOURCE_API_KEY" "$API/private/tdnet/source-originals/1234/140120261115123456/$RECORD_SHA256/financial-observations/1"
```

### 四季報数値の発行号別参照（合成例）

```bash
curl -X POST -H "Authorization: Bearer $SHIKIHO_API_KEY" -H 'Content-Type: application/json' \
  -d '{"codes":["1234"],"edition_date":"2026-09-16","metrics":["eps","dps"],"limit":10}' \
  "$API/private/shikiho/summary/query"
```

```json
{
  "schema_version": 1,
  "edition_date": "2026-09-16",
  "source": "sbi-shikiho",
  "parser_version": "shikiho-summary-v1",
  "release_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "query_fingerprint": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "requested_count": 1,
  "offset": 0,
  "next_offset": null,
  "items": [{"code":"1234","status":"not_saved","record":null}]
}
```

上記はv1形式の例。v2では金融業固有指標も選択できる（`operating_revenue`, `ordinary_revenue`, `net_business_profit`, `net_insurance`, `pretax_profit`）。`not_saved` は選択releaseに含まれない銘柄。次ページでは返却の `release_id`、`query_fingerprint`、`next_offset` を同一検索条件とともに渡す。private,no-storeで保存本文の再配信をしない。


### TDnet 財務観測完了証跡（private）

`GET /private/tdnet/source-originals/financial-day-completion/{day}/{eligibility_as_of}/{extractor_version}` は既存の非公開原本認証を使う。日別公開一覧と同じSHAに固定された選定・財務観測完了証跡を `{ "completion": {...}, "selection": {...} }` として返す。日付範囲は最大7暦日。no-store、本文SHAヘッダーを返す。不存在404、選定競合や公開一覧変更409、不整合・通信障害503。読取専用で、承認・登録・財務採用の作用はない。
