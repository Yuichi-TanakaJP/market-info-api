"""Strict immutable TDnet original archive wire contract; no network acquisition."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.dividend_source_wire import parse_object

PREFIX = "tdnet/source-original/v1"
MAX_RECORD_BYTES = 16384
ZIP_LIMIT = 4 * 1024 * 1024
PDF_LIMIT = 16 * 1024 * 1024
HASH = r"^[0-9a-f]{64}$"

# Pin the publication day independently: it can differ from the date in the ID.
_REVIEWED_REGIONAL_PDFS = {
    ("3808", "140120261105565227", "2026-11-05"): (
        "https://www.nse.or.jp/listing/search/files/140120261105565227.pdf",
        "37a72bbdd6f792f3525af5a8e58fd43b9321ff3661ac58d6056a52ea4c9c6d47",
    ),
    ("1869", "140120261105565325", "2026-11-05"): (
        "https://www.nse.or.jp/listing/search/files/140120261105565325.pdf",
        "c4129b808f16ec6540413218f76af1201baa139a855194984800290b5c2d3f19",
    ),
    ("1869", "140120261105565332", "2026-11-05"): (
        "https://www.nse.or.jp/listing/search/files/140120261105565332.pdf",
        "c128c719d3ac2c5f788dded936d8be84d3e3770a3a01b74cf44b5e3aab6f83e8",
    ),
    ("1869", "140120261104564146", "2026-11-05"): (
        "https://www.nse.or.jp/listing/search/files/140120261104564146.pdf",
        "45fadfbeb0e3a3bf1633af8788d6b4cba2e52cba11ca6292b10219982ee17e5f",
    ),
    ("1869", "140120261104564191", "2026-11-05"): (
        "https://www.nse.or.jp/listing/search/files/140120261104564191.pdf",
        "8378e7b6a4b1c8260f4133c2263bb016c1c41716122920c056e0432633699193",
    ),
    ("1869", "140120261104564198", "2026-11-05"): (
        "https://www.nse.or.jp/listing/search/files/140120261104564198.pdf",
        "ccdf0e8de2980b25d02fb879a519021c99acb81983ef83d2c0e33648cb31b987",
    ),
    ("8559", "140120261102562615", "2026-11-02"): (
        "https://www.fse.or.jp/files/lis_tkj/26110285590.pdf",
        "66b90bddbf1ea9459364ac70d3249b7343faca1a405e3281124e24644c215114",
    ),
}


def digest(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def canonical_bytes(record) -> bytes:
    value = record.model_dump() if isinstance(record, BaseModel) else record
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


class SourceOriginal(BaseModel):
    """Saved v1 metadata. Only reviewed TDnet PDFs may use a pinned NSE or FSE retrieval URL."""

    model_config = ConfigDict(extra="forbid", strict=True)
    schema_version: Literal["tdnet-source-original-v1"]
    security_code: str = Field(pattern=r"^[0-9A-Z]{4}$")
    disclosure_id: str = Field(pattern=r"^[0-9]{18}$")
    disclosure_date: str
    source_kind: Literal["xbrl_zip", "pdf"]
    official_url: str
    retrieved_url: str
    retrieved_at: str = Field(max_length=32)
    content_sha256: str = Field(pattern=HASH)
    byte_length: int = Field(gt=0)
    media_type: Literal["application/zip", "application/pdf"]

    @field_validator("disclosure_date")
    @classmethod
    def valid_day(cls, value):
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError("noncanonical date")
        return value

    @field_validator("retrieved_at")
    @classmethod
    def valid_time(cls, value):
        if not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:[.][0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})",
            value,
        ):
            raise ValueError("timezone-aware ISO timestamp required")
        if datetime.fromisoformat(value.replace("Z", "+00:00")).utcoffset() is None:
            raise ValueError("missing timezone")
        return value

    @model_validator(mode="after")
    def binding(self):
        suffix = "zip" if self.source_kind == "xbrl_zip" else "pdf"
        expected_type = "application/zip" if suffix == "zip" else "application/pdf"
        if self.media_type != expected_type or self.byte_length > self.content_limit:
            raise ValueError("content type or size mismatch")
        tdnet = r"https://www\.release\.tdnet\.info/inbs/([0-9]{18})\." + suffix
        jpx = (
            r"https://www2\.jpx\.co\.jp/disc/"
            + self.security_code
            + r"0/([0-9]{18})\."
            + suffix
        )
        primary = re.fullmatch(tdnet, self.official_url)
        official = primary or re.fullmatch(jpx, self.official_url)
        if official is None or (suffix == "pdf" and official[1] != self.disclosure_id):
            raise ValueError("invalid official URL identity")
        fallback = (
            f"https://www2.jpx.co.jp/disc/{self.security_code}0/{official[1]}.{suffix}"
        )
        if self.retrieved_url != self.official_url and not (
            primary and (self.retrieved_url == fallback or self._regional_pdf())
        ):
            raise ValueError("invalid retrieval binding")
        return self

    def _regional_pdf(self) -> bool:
        if self.source_kind != "pdf":
            return False
        key = (self.security_code, self.disclosure_id, self.disclosure_date)
        return _REVIEWED_REGIONAL_PDFS.get(key) == (
            self.retrieved_url,
            self.content_sha256,
        )

    @property
    def content_limit(self):
        return ZIP_LIMIT if self.source_kind == "xbrl_zip" else PDF_LIMIT

    @property
    def raw_key(self):
        extension = "zip" if self.source_kind == "xbrl_zip" else "pdf"
        return f"{PREFIX}/objects/{self.content_sha256}.{extension}"


def parse_record(
    body: bytes, security_code: str, disclosure_id: str, record_sha256: str
) -> SourceOriginal:
    record = SourceOriginal.model_validate(parse_object(body, MAX_RECORD_BYTES))
    if canonical_bytes(record) != body or digest(body) != record_sha256:
        raise ValueError("record canonical bytes or hash mismatch")
    if (record.security_code, record.disclosure_id) != (security_code, disclosure_id):
        raise ValueError("record selector mismatch")
    return record


def validate_content(body: bytes, record: SourceOriginal) -> None:
    magic = b"PK\x03\x04" if record.source_kind == "xbrl_zip" else b"%PDF-"
    if (
        len(body) != record.byte_length
        or len(body) > record.content_limit
        or digest(body) != record.content_sha256
        or not body.startswith(magic)
    ):
        raise ValueError("original content integrity mismatch")
