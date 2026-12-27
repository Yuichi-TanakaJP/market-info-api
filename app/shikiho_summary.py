"""Pinned, bounded numeric projections of saved Shikiho observations."""

import hashlib
import json
import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_RELEASE_BYTES = 2 * 1024 * 1024
MAX_MANIFEST_BYTES = 4096
MAX_PAGE_BYTES = 28 * 1024
MAX_PAGE_SHARDS = 2
Code = Annotated[str, Field(pattern=r"^[0-9][0-9A-Z]{3}$")]
Sha = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Month = Annotated[str, Field(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]
Number = Annotated[str, Field(pattern=r"^-?[0-9]+(?:\.[0-9]+)?$", max_length=64)]
Label = Annotated[str, Field(pattern=r"^[連単◇◎□＊会]?[0-9]{2}\.[0-9]{1,2}(?:[～〜][0-9]{1,2})?[予変*＊※]*$", max_length=40)]
Origin = Literal["shikiho_forecast", "company_forecast_reported_in_shikiho", "actual_reported_in_shikiho", "unknown"]
Metric = Literal["revenue", "operating_profit", "ordinary_profit", "net_income", "eps", "dps",
                 "operating_revenue", "ordinary_revenue", "net_business_profit", "net_insurance", "pretax_profit"]
METRICS = {"revenue", "operating_profit", "ordinary_profit", "net_income", "eps", "dps"}
# Each supported layout exposes exactly the source-specific additions and
# leaves any displaced common measure unresolved.
_V2_LAYOUTS = {
    frozenset(): frozenset(),
    frozenset({"pretax_profit"}): frozenset({"ordinary_profit"}),
    frozenset({"operating_revenue", "pretax_profit"}): frozenset({"revenue", "ordinary_profit"}),
    frozenset({"ordinary_revenue", "net_business_profit"}): frozenset({"revenue", "operating_profit"}),
    frozenset({"ordinary_revenue", "net_insurance", "pretax_profit"}):
        frozenset({"revenue", "operating_profit", "ordinary_profit"}),
}

Version = Annotated[int, Field(ge=1, le=1)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Amount(StrictModel):
    state: Literal["point", "range", "missing", "unresolved"]
    value: Number | None
    lower: Number | None
    upper: Number | None

    @model_validator(mode="after")
    def shape(self):
        if self.state == "point":
            valid = self.value is not None and self.lower is None and self.upper is None
        elif self.state == "range":
            valid = (self.value is None and self.lower is not None and self.upper is not None
                     and Decimal(self.lower) <= Decimal(self.upper))
        else:
            valid = self.value is self.lower is self.upper is None
        if not valid:
            raise ValueError("invalid amount state")
        return self


class Period(StrictModel):
    period_label: Label
    period_end_month: Month | None
    period_kind: Literal["annual", "half_year", "transition", "unknown"]
    scope: Literal["consolidated", "non_consolidated", "unknown"]
    origin: Origin
    metrics: dict[Metric, Amount]
    share_basis_status: Literal["unknown"]
    period_comparability: Literal["unknown", "not_comparable"]
    dps_component_hint: Literal["unknown", "special_included", "commemorative_included", "mixed_included"]


class Dividend(StrictModel):
    period_label: Label
    period_end_month: Month | None
    origin: Literal["shikiho_forecast", "actual_reported_in_shikiho", "unknown"]
    leg: Literal["interim", "final", "unknown"]
    component_kind: Literal["ordinary", "special", "commemorative", "unknown"]
    amount: Amount


class SummaryRecord(StrictModel):
    code: Code
    observed_at: AwareDatetime
    source_record_sha256: Sha
    status: Literal["ok", "partial", "unresolved"]
    periods: list[Period]
    dividends: list[Dividend]
    dividend_components_status: Literal["unknown", "unresolved"]


class Manifest(StrictModel):
    schema_version: Version
    edition_date: date
    release_id: Sha


class Release(StrictModel):
    schema_version: Version
    edition_date: date
    source: Literal["sbi-shikiho"]
    parser_version: Literal["shikiho-summary-v1", "shikiho-summary-v2"]
    records: list[SummaryRecord] = Field(min_length=1)

    @model_validator(mode="after")
    def coverage(self):
        if len({record.code for record in self.records}) != len(self.records):
            raise ValueError("duplicate release code")
        for record in self.records:
            seen = set()
            for period in record.periods:
                if (not METRICS.issubset(period.metrics)
                        or self.parser_version == "shikiho-summary-v1" and set(period.metrics) != METRICS):
                    raise ValueError("incomplete release metrics")
                if self.parser_version == "shikiho-summary-v2":
                    displaced = _V2_LAYOUTS.get(frozenset(period.metrics) - METRICS)
                    if displaced is None or any(period.metrics[name].state != "unresolved" for name in displaced):
                        raise ValueError("invalid financial measure layout")
                numbers = tuple(int(value) for value in re.findall(r"[0-9]+", period.period_label))
                identity = (numbers, period.period_kind, period.scope, period.origin)
                if identity in seen:
                    raise ValueError("duplicate release period")
                seen.add(identity)
        return self


class ShardDescriptor(StrictModel):
    sha256: Sha
    codes: list[Code] = Field(min_length=1, max_length=10_000)


class ReleaseIndex(StrictModel):
    schema_version: Annotated[int, Field(ge=2, le=2)]
    edition_date: date
    source: Literal["sbi-shikiho"]
    parser_version: Literal["shikiho-summary-v1", "shikiho-summary-v2"]
    shards: list[ShardDescriptor] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def coverage(self):
        codes = [code for shard in self.shards for code in shard.codes]
        if (
            len(codes) > 10_000 or codes != sorted(set(codes))
            or len({shard.sha256 for shard in self.shards}) != len(self.shards)
        ):
            raise ValueError("invalid shard index coverage")
        return self


class SummaryQuery(StrictModel):
    codes: list[Code] = Field(min_length=1, max_length=100)
    edition_date: Annotated[str, Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")]
    release_id: Sha | None = None
    query_fingerprint: Sha | None = None
    offset: int = Field(default=0, ge=0, le=99)
    limit: int = Field(default=20, ge=1, le=50)
    period_end_months: list[Month] | None = Field(default=None, min_length=1, max_length=100)
    origins: list[Origin] | None = Field(default=None, min_length=1, max_length=4)
    metrics: list[Metric] | None = Field(default=None, min_length=1, max_length=11)

    @field_validator("codes", mode="before")
    @classmethod
    def normalize_codes(cls, value):
        if isinstance(value, list):
            return [code.strip().upper() if isinstance(code, str) else code for code in value]
        return value

    @model_validator(mode="after")
    def valid_query(self):
        date.fromisoformat(self.edition_date)
        if self.offset >= len(self.codes):
            raise ValueError("offset outside requested codes")
        if self.offset and (self.release_id is None or self.query_fingerprint is None):
            raise ValueError("continuation requires release and query fingerprint")
        for values in (self.codes, self.period_end_months, self.origins, self.metrics):
            if values is not None and len(values) != len(set(values)):
                raise ValueError("duplicates in query")
        return self

    def fingerprint(self, release_id: str) -> str:
        query = {
            "codes": self.codes, "edition_date": self.edition_date, "release_id": release_id,
            "period_end_months": sorted(self.period_end_months) if self.period_end_months else None,
            "origins": sorted(self.origins) if self.origins else None,
            "metrics": sorted(self.metrics) if self.metrics else None,
        }
        return hashlib.sha256(json_bytes(query)).hexdigest()


class SummaryItem(StrictModel):
    code: Code
    status: Literal["ok", "not_saved"]
    record: SummaryRecord | None


class SummaryPage(StrictModel):
    schema_version: Version
    edition_date: str
    release_id: Sha
    query_fingerprint: Sha
    source: Literal["sbi-shikiho"]
    parser_version: Literal["shikiho-summary-v1", "shikiho-summary-v2"]
    requested_count: int
    offset: int
    next_offset: int | None
    items: list[SummaryItem]


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate object member")
        result[key] = value
    return result


def decode_unique_json(body: bytes):
    return json.loads(body, object_pairs_hook=_unique_object)


def unique_json(body: bytes) -> bytes:
    # Detect duplicate keys before strict Pydantic JSON validation.
    decode_unique_json(body)
    return body


def json_bytes(value: dict) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _matches(row: dict, query: SummaryQuery) -> bool:
    return ((query.period_end_months is None or row["period_end_month"] in query.period_end_months)
            and (query.origins is None or row["origin"] in query.origins))


def make_page(
    query: SummaryQuery, release_id: str, parser_version: str,
    indexed: dict[str, SummaryRecord], *, stop_before: int | None = None,
) -> bytes:
    result = {
        "schema_version": 1, "edition_date": query.edition_date, "release_id": release_id,
        "query_fingerprint": query.fingerprint(release_id), "source": "sbi-shikiho",
        "parser_version": parser_version, "requested_count": len(query.codes),
        "offset": query.offset, "next_offset": None, "items": [],
    }
    body = b""
    end = min(query.offset + query.limit, len(query.codes))
    if stop_before is not None:
        end = min(end, stop_before)
    for index in range(query.offset, end):
        code = query.codes[index]
        record = indexed.get(code)
        projected = record.model_dump(mode="json") if record is not None else None
        if projected is not None:
            projected["periods"] = [row for row in projected["periods"] if _matches(row, query)]
            projected["dividends"] = [row for row in projected["dividends"] if _matches(row, query)]
            if query.metrics is not None:
                if "dps" not in query.metrics:
                    projected["dividends"] = []
                for row in projected["periods"]:
                    row["metrics"] = {name: row["metrics"].get(name, {
                        "state": "unresolved", "value": None, "lower": None, "upper": None,
                    }) for name in query.metrics}
        result["items"].append({"code": code, "status": "ok" if record else "not_saved", "record": projected})
        result["next_offset"] = index + 1 if index + 1 < len(query.codes) else None
        candidate = json_bytes(result)
        if len(candidate) > MAX_PAGE_BYTES:
            if not body:
                raise ValueError("summary item exceeds page limit")
            break
        body = candidate
    return body
