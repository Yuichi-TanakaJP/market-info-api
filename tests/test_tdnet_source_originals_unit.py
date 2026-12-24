"""Synthetic complete wire shape, integrity/authentication and failure boundaries."""

import asyncio
import json
import os
from pathlib import Path

os.environ.setdefault("R2_PUBLIC_BASE_URL", "https://example.invalid")
import pytest
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from app import config
from app.main import app
from app.routers import tdnet_source_originals as mod
from app.tdnet_source_original import (
    SourceOriginal,
    canonical_bytes,
    digest,
    parse_record,
    validate_content,
)

AUTH = {"Authorization": "Bearer synthetic-original-test"}


@pytest.fixture
def saved(monkeypatch):
    data = json.loads(
        Path(__file__)
        .with_name("fixtures")
        .joinpath("tdnet_source_original/synthetic_full_shape.json")
        .read_text()
    )
    raw = b"PK\x03\x04test"
    data["content_sha256"] = digest(raw)
    model = SourceOriginal.model_validate(data)
    body = canonical_bytes(model)
    sha = digest(body)
    path = f"/private/tdnet/source-originals/1234/{model.disclosure_id}/{sha}"
    key = f"{mod.PREFIX}/by-code/1234/documents/{model.disclosure_id}/{sha}.json"
    objects = {key: body, model.raw_key: raw}
    reads = []

    async def read(key, limit, *, available_chunks=False):
        reads.append((key, limit))
        if key not in objects:
            raise ClientError({"Error": {"Code": "NoSuchKey"}}, "GetObject")
        if len(objects[key]) > limit:
            raise ValueError("oversize")
        return objects[key]

    monkeypatch.setattr(mod.storage, "read_bytes", read)
    monkeypatch.setattr(config, "DIVIDEND_SOURCE_API_KEY", "synthetic-original-test")
    return data, body, raw, path, objects, reads


def test_exact_full_shape_and_content(saved):
    data, body, raw, path, objects, reads = saved
    with TestClient(app) as c:
        a = c.get(path, headers=AUTH)
        b = c.get(path + "/content", headers=AUTH)
    assert a.status_code == b.status_code == 200
    assert a.content == body and b.content == raw
    assert a.headers["x-content-sha256"] == digest(body)
    assert b.headers["x-content-sha256"] == digest(raw)
    assert b.headers["x-source-record-sha256"] == digest(body)
    assert b.headers["content-type"] == data["media_type"]
    for r in (a, b):
        assert r.headers["cache-control"] == "private, no-store"
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["content-disposition"].startswith("attachment;")
    assert len(reads) == 3


@pytest.mark.parametrize("size", [16 * 1024 * 1024, 16 * 1024 * 1024 + 1])
def test_pdf_content_size_boundary(saved, size):
    data, _, _, path, objects, reads = saved
    raw = b"%PDF-1.4".ljust(size, b" ")
    url = f"https://www.release.tdnet.info/inbs/{data['disclosure_id']}.pdf"
    record = canonical_bytes(
        data | {
            "source_kind": "pdf",
            "official_url": url,
            "retrieved_url": url,
            "content_sha256": digest(raw),
            "byte_length": size,
            "media_type": "application/pdf",
        }
    )
    pin = digest(record)
    path = f"{path.rsplit('/', 1)[0]}/{pin}"
    objects[f"{mod.PREFIX}/by-code/1234/documents/{data['disclosure_id']}/{pin}.json"] = record
    raw_key = f"{mod.PREFIX}/objects/{digest(raw)}.pdf"
    objects[raw_key] = raw

    with TestClient(app) as client:
        response = client.get(path + "/content", headers=AUTH)

    if size == 16 * 1024 * 1024:
        assert response.status_code == 200
        assert response.content == raw
        assert response.headers["X-Source-Record-SHA256"] == pin
        assert reads[-1] == (raw_key, size)
    else:
        assert response.status_code == 503
        assert len(reads) == 1


def test_auth_before_invalid_selector_or_storage(saved, monkeypatch):
    *_, reads = saved
    with TestClient(app) as c:
        assert c.get("/private/tdnet/source-originals/bad/bad/bad").status_code == 401
        assert (
            c.get(
                "/private/tdnet/source-originals/bad/bad/bad", headers=AUTH
            ).status_code
            == 400
        )
        monkeypatch.setattr(config, "DIVIDEND_SOURCE_API_KEY", "")
        assert c.get(saved[3], headers=AUTH).status_code == 503
    assert reads == []


def test_missing_and_corrupt(saved):
    _, body, _, path, objects, reads = saved
    with TestClient(app) as c:
        key = next(iter(objects))
        objects[key] = body + b" "
        assert c.get(path + "/content", headers=AUTH).status_code == 503
        assert len(reads) == 1
        del objects[key]
        assert c.get(path, headers=AUTH).status_code == 404


def test_raw_corruption_and_storage_error(saved, monkeypatch):
    *_, path, objects, reads = saved
    with TestClient(app) as c:
        raw_key = list(objects)[1]
        objects[raw_key] = b"bad"
        assert c.get(path + "/content", headers=AUTH).status_code == 503

        async def bad(*args):
            raise RuntimeError("storage unavailable")

        monkeypatch.setattr(mod.storage, "read_bytes", bad)
        assert c.get(path, headers=AUTH).status_code == 503


@pytest.mark.parametrize(
    "change",
    [
        {"byte_length": True},
        {"byte_length": 4194305},
        {"extra": 1},
        {"disclosure_date": "20261115"},
        {"retrieved_at": "2026-11-15T12:00:00"},
        {"media_type": "application/pdf"},
        {"retrieved_url": "https://evil.invalid/test.zip"},
        {
            "official_url": "https://www.release.tdnet.info:443/inbs/140120261115654321.zip"
        },
    ],
)
def test_schema_rejects_invalid(saved, change):
    data = saved[0] | change
    with pytest.raises(ValueError):
        SourceOriginal.model_validate(data)


_REGIONAL_PDFS = [
    (
        "3808", "140120261105565227", "2026-11-05",
        "37a72bbdd6f792f3525af5a8e58fd43b9321ff3661ac58d6056a52ea4c9c6d47",
    ),
    (
        "1869", "140120261105565325", "2026-11-05",
        "c4129b808f16ec6540413218f76af1201baa139a855194984800290b5c2d3f19",
    ),
    (
        "1869", "140120261105565332", "2026-11-05",
        "c128c719d3ac2c5f788dded936d8be84d3e3770a3a01b74cf44b5e3aab6f83e8",
    ),
    (
        "1869", "140120261104564146", "2026-11-05",
        "45fadfbeb0e3a3bf1633af8788d6b4cba2e52cba11ca6292b10219982ee17e5f",
    ),
    (
        "1869", "140120261104564191", "2026-11-05",
        "8378e7b6a4b1c8260f4133c2263bb016c1c41716122920c056e0432633699193",
    ),
    (
        "1869", "140120261104564198", "2026-11-05",
        "ccdf0e8de2980b25d02fb879a519021c99acb81983ef83d2c0e33648cb31b987",
    ),
    (
        "8559", "140120261102562615", "2026-11-02",
        "66b90bddbf1ea9459364ac70d3249b7343faca1a405e3281124e24644c215114",
    ),
]


def regional_pdf(data, entry):
    code, doc, day, sha = entry
    return data | {
        "security_code": code,
        "disclosure_id": doc,
        "disclosure_date": day,
        "source_kind": "pdf",
        "media_type": "application/pdf",
        "official_url": f"https://www.release.tdnet.info/inbs/{doc}.pdf",
        "retrieved_url": (
            "https://www.fse.or.jp/files/lis_tkj/26110285590.pdf"
            if code == "8559"
            else f"https://www.nse.or.jp/listing/search/files/{doc}.pdf"
        ),
        "byte_length": 9,
        "content_sha256": sha,
    }


@pytest.mark.parametrize("entry", _REGIONAL_PDFS, ids=lambda entry: entry[1])
def test_regional_pdf_keeps_tdnet_reference_and_checks_content(saved, entry):
    data = regional_pdf(saved[0], entry)
    code, doc = data["security_code"], data["disclosure_id"]
    body = canonical_bytes(data)
    pin = digest(body)
    url_sha = digest(data["official_url"].encode("ascii"))
    prefix = f"{mod.PREFIX}/by-code/{code}/documents/{doc}"
    objects = saved[4]
    objects[f"{prefix}/references/{url_sha}.json"] = body
    objects[f"{prefix}/{pin}.json"] = body
    # Matching length and PDF magic must not bypass the reviewed content digest.
    objects[f"{mod.PREFIX}/objects/{data['content_sha256']}.pdf"] = b"%PDF-test"
    path = f"/private/tdnet/source-originals/{code}/{doc}"
    with TestClient(app) as client:
        reference = client.get(f"{path}/references/{url_sha}", headers=AUTH)
        metadata = client.get(f"{path}/{pin}", headers=AUTH)
        content = client.get(f"{path}/{pin}/content", headers=AUTH)
    assert reference.status_code == metadata.status_code == 200
    assert reference.content == metadata.content == body
    assert reference.headers["X-Content-SHA256"] == pin
    assert content.status_code == 503
    assert saved[5][-1][0] == f"{mod.PREFIX}/objects/{data['content_sha256']}.pdf"


@pytest.mark.parametrize("entry", [_REGIONAL_PDFS[0], _REGIONAL_PDFS[-1]], ids=["nse", "fse"])
def test_regional_pdf_rejects_partial_or_unreviewed_bindings(saved, entry):
    data = regional_pdf(saved[0], entry)
    code, doc = data["security_code"], data["disclosure_id"]
    url = data["retrieved_url"]
    other_doc = "140120261105999999"
    for change in (
        {"security_code": "9999"},
        {"disclosure_date": "2026-11-03"},
        {"content_sha256": "a" * 64},
        {
            "disclosure_id": other_doc,
            "official_url": data["official_url"].replace(doc, other_doc),
            "retrieved_url": url.replace(doc, other_doc),
        },
        {"retrieved_url": url.replace(".pdf", "1.pdf")},
        {"retrieved_url": url.replace("https:", "http:")},
        {"retrieved_url": url.replace(".jp/", ".jp.evil.invalid/")},
        {"retrieved_url": url.replace(".jp/", ".jp:443/")},
        {"retrieved_url": url + "?download=1"},
        {"retrieved_url": url + "#page=1"},
        {"retrieved_url": "https://example.invalid/redirect?to=" + url},
        {"official_url": url},
        {"official_url": f"https://www2.jpx.co.jp/disc/{code}0/{doc}.pdf"},
        {
            "source_kind": "xbrl_zip",
            "media_type": "application/zip",
            "official_url": data["official_url"].replace(".pdf", ".zip"),
        },
    ):
        with pytest.raises(ValueError):
            SourceOriginal.model_validate(data | change)


def test_jpx_pdf_direct_or_tdnet_fallback_still_valid(saved):
    data = regional_pdf(saved[0], _REGIONAL_PDFS[0])
    jpx = "https://www2.jpx.co.jp/disc/38080/140120261105565227.pdf"
    SourceOriginal.model_validate(data | {"retrieved_url": jpx})
    SourceOriginal.model_validate(data | {"official_url": jpx, "retrieved_url": jpx})


def test_pdf_and_strict_json(saved):
    data = saved[0] | {
        "source_kind": "pdf",
        "media_type": "application/pdf",
        "official_url": "https://www.release.tdnet.info/inbs/140120261115123456.pdf",
        "retrieved_url": "https://www.release.tdnet.info/inbs/140120261115123456.pdf",
        "byte_length": 9,
        "content_sha256": digest(b"%PDF-test"),
    }
    record = SourceOriginal.model_validate(data)
    validate_content(b"%PDF-test", record)
    data["official_url"] = data["official_url"].replace("123456", "999999")
    with pytest.raises(ValueError):
        SourceOriginal.model_validate(data)
    for body in (b'{"x":1,"x":2}', b'{"x":NaN}', b"[]", b"x" * 16385):
        with pytest.raises(ValueError):
            parse_record(body, "1234", "140120261115123456", digest(body))


@pytest.mark.asyncio
async def test_cancellation_is_not_translated(saved, monkeypatch):
    async def cancelled(*args):
        raise asyncio.CancelledError()

    monkeypatch.setattr(mod.storage, "read_bytes", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await mod._read("1234", "140120261115123456", digest(saved[1]))


@pytest.mark.parametrize(
    "timestamp",
    [
        "2026-11-15 12:00:00Z",
        "2026-11-15T12:00:00,123Z",
        "2026-11-15T12:00:00.1234567Z",
        "2026-11-15T12:00Z",
        "2026-11-15T12:00:00",
        "2026-11-15T12:00:00+",
    ],
)
def test_retrieval_timestamp_rejects_noncontract_forms(saved, timestamp):
    with pytest.raises(ValueError):
        SourceOriginal.model_validate(saved[0] | {"retrieved_at": timestamp})


@pytest.mark.parametrize(
    "timestamp",
    [
        "2026-11-15T12:00:00Z",
        "2026-11-15T12:00:00.123456Z",
        "2026-11-15T12:00:00.123456+09:00",
    ],
)
def test_retrieval_timestamp_accepts_contract_forms(saved, timestamp):
    assert (
        SourceOriginal.model_validate(
            saved[0] | {"retrieved_at": timestamp}
        ).retrieved_at
        == timestamp
    )


def test_saved_record_missing_raw_is_unavailable(saved):
    _, _, _, path, objects, _ = saved
    del objects[list(objects)[1]]
    with TestClient(app) as client:
        assert client.get(path, headers=AUTH).status_code == 200
        response = client.get(path + "/content", headers=AUTH)
        assert response.status_code == 503
        assert response.headers["cache-control"] == "private, no-store"


def reference_path(saved):
    data, body, _, _, objects, _ = saved
    url_sha = digest(data["official_url"].encode("ascii"))
    prefix = f"{mod.PREFIX}/by-code/1234/documents/{data['disclosure_id']}"
    key = f"{prefix}/references/{url_sha}.json"
    objects[key] = body
    return (
        f"/private/tdnet/source-originals/1234/{data['disclosure_id']}/references/{url_sha}",
        key,
    )


def test_reference_resolves_complete_shape_and_pinned_record(saved):
    path, key = reference_path(saved)
    with TestClient(app) as client:
        response = client.get(path, headers=AUTH)
    assert response.status_code == 200
    assert response.content == saved[1]
    assert response.headers["x-content-sha256"] == digest(saved[1])
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-disposition"].startswith("attachment;")
    assert len(saved[-1]) == 2
    assert saved[-1][0] == (key, mod.MAX_RECORD_BYTES)
    assert saved[-1][1][0].endswith(digest(saved[1]) + ".json")


def test_reference_auth_precedes_selector_and_storage(saved):
    with TestClient(app) as client:
        path = "/private/tdnet/source-originals/bad/bad/references/bad"
        assert client.get(path).status_code == 401
        assert client.get(path, headers=AUTH).status_code == 400
    assert saved[-1] == []


def test_reference_missing_is_pending_not_absent_disclosure(saved):
    path, key = reference_path(saved)
    del saved[4][key]
    with TestClient(app) as client:
        assert client.get(path, headers=AUTH).status_code == 404
    assert len(saved[-1]) == 1


@pytest.mark.parametrize(
    "corruption",
    [
        "noncanonical",
        "wrong_issuer",
        "wrong_id",
        "wrong_url",
        "oversize",
        "missing_pinned",
        "different_pinned",
    ],
)
def test_reference_rejects_corrupt_or_uncommitted_metadata(saved, corruption):
    path, key = reference_path(saved)
    data, body, _, _, objects, reads = saved
    pinned_key = next(iter(objects))
    if corruption == "noncanonical":
        objects[key] = body + b" "
    elif corruption == "wrong_issuer":
        objects[key] = canonical_bytes(data | {"security_code": "9999"})
    elif corruption == "wrong_id":
        objects[key] = canonical_bytes(data | {"disclosure_id": "140120261115999999"})
    elif corruption == "wrong_url":
        objects[key] = canonical_bytes(
            data | {"official_url": data["official_url"].replace(".zip", ".zip?")}
        )
    elif corruption == "oversize":
        objects[key] = b"x" * (mod.MAX_RECORD_BYTES + 1)
    elif corruption == "missing_pinned":
        del objects[pinned_key]
    else:
        objects[pinned_key] = b"{}"
    with TestClient(app) as client:
        assert client.get(path, headers=AUTH).status_code == 503
    assert len(reads) == (2 if corruption.endswith("pinned") else 1)


def test_reference_rejects_valid_record_at_other_url_hash(saved):
    path, key = reference_path(saved)
    bad_sha = "a" * 64
    objects = saved[4]
    objects[key.replace(key.rsplit("/", 1)[1], bad_sha + ".json")] = saved[1]
    with TestClient(app) as client:
        assert (
            client.get(path.rsplit("/", 1)[0] + "/" + bad_sha, headers=AUTH).status_code
            == 503
        )
    assert len(saved[-1]) == 1


@pytest.mark.asyncio
async def test_reference_cancellation_propagates(saved, monkeypatch):
    async def cancelled(*args):
        raise asyncio.CancelledError()

    monkeypatch.setattr(mod.storage, "read_bytes", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await mod.reference("1234", saved[0]["disclosure_id"], "a" * 64)


def test_only_original_content_opts_into_available_byte_reads(saved, monkeypatch):
    original = mod.storage.read_bytes
    modes = []

    async def observed(key, limit, *, available_chunks=False):
        modes.append(available_chunks)
        return await original(key, limit, available_chunks=available_chunks)

    monkeypatch.setattr(mod.storage, "read_bytes", observed)
    with TestClient(app) as client:
        assert client.get(saved[3], headers=AUTH).status_code == 200
        assert client.get(saved[3] + "/content", headers=AUTH).status_code == 200
    assert modes == [False, False, True]


def test_fast_content_read_still_requires_exact_pinned_sha(saved, monkeypatch):
    data, _, raw, path, objects, _ = saved
    key = next(key for key in objects if "/objects/" in key)
    # Same length and valid ZIP magic: only the pinned digest distinguishes it.
    objects[key] = raw[:-1] + bytes([raw[-1] ^ 1])
    assert len(objects[key]) == len(raw) and objects[key].startswith(b"PK\x03\x04")
    original = mod.storage.read_bytes
    fast_reads = []

    async def observed(key, limit, *, available_chunks=False):
        if available_chunks:
            fast_reads.append(key)
        return await original(key, limit, available_chunks=available_chunks)

    monkeypatch.setattr(mod.storage, "read_bytes", observed)
    with TestClient(app) as client:
        response = client.get(path + "/content", headers=AUTH)
    assert response.status_code == 503
    assert fast_reads == [key]


def test_financial_observations_pass_through_and_fail_closed(saved):
    data, record, _, path, objects, reads = saved
    pin = digest(record)
    versioned = path + "/financial-observations/1"
    batch = {
        "schema_version": "tdnet-financial-observation-batch-v1",
        "extractor_version": "1",
        "security_code": data["security_code"],
        "disclosure_id": data["disclosure_id"],
        "published_at": data["disclosure_date"] + "T15:00:00+09:00",
        "publication_time_basis": "caller_supplied",
        "official_url": data["official_url"],
        "content_sha256": data["content_sha256"],
        "record_sha256": pin,
        "member": "entry.htm",
        "observations": [{"metric": "revenue", "amount": {"point": "123"}}],
        "issues": [],
        "dividend_status": "no_supported_facts",
    }
    key = (
        f"tdnet/financial-observations/v1/{data['security_code']}/{data['disclosure_id']}/"
        f"{data['content_sha256']}/1.json"
    )
    body = canonical_bytes(batch)
    with TestClient(app) as c:
        assert c.get(versioned).status_code == 401
        assert not reads
        assert c.get(versioned, headers=AUTH).status_code == 404
        objects[key] = body
        response = c.get(versioned, headers=AUTH)
        assert response.status_code == 200
        assert response.content == body
        assert response.headers["x-content-sha256"] == digest(body)
        assert response.headers["x-source-record-sha256"] == pin
        assert response.headers["cache-control"] == "private, no-store"
        assert (
            c.get(path + "/financial-observations/01", headers=AUTH).status_code == 400
        )
        objects[key] = canonical_bytes(batch | {"record_sha256": "0" * 64})
        assert c.get(versioned, headers=AUTH).status_code == 503


def test_private_financial_lineage_is_authenticated_and_pinned(saved):
    _, _, _, _, objects, reads = saved
    code = "3808"
    notice = "140120261111573873"
    body = canonical_bytes(
        {
            "schema_version": "tdnet-financial-lineage-v1",
            "security_code": code,
            "notice_id": notice,
        }
    )
    pin = digest(body)
    key = f"tdnet/financial-lineage/v1/{code}/{notice}/{pin}.json"
    path = f"/private/tdnet/source-originals/financial-lineage/{code}/{notice}/{pin}"
    objects[key] = body
    with TestClient(app) as client:
        assert client.get(path).status_code in (401, 403)
        assert not reads
        response = client.get(path, headers=AUTH)
        assert response.status_code == 200
        assert response.content == body
        assert response.headers["X-Content-SHA256"] == pin
        objects[key] = b"{}"
        assert client.get(path, headers=AUTH).status_code == 503


def test_reviewed_day_is_private_and_dated(saved, monkeypatch):
    _, _, _, _, objects, reads = saved
    day = "2026-12-16"
    key = f"tdnet/financial-lineage/v1/reviewed-days/{day}.json"
    path = f"/private/tdnet/source-originals/financial-reviewed-days/{day}"
    inventory = {"target_date": day, "items": []}

    async def current_inventory(*args):
        return inventory

    monkeypatch.setattr(mod, "get_disclosures_by_date", current_inventory)
    packet = {
        "schema_version": "tdnet-financial-reviewed-day-v1",
        "inventory_sha256": digest(canonical_bytes(inventory)),
        "date": day,
        "entries": [],
    }
    body = canonical_bytes(packet)
    with TestClient(app) as client:
        assert client.get(path).status_code in (401, 403)
        assert not reads
        assert client.get(path, headers=AUTH).status_code == 404
        objects[key] = body
        response = client.get(path, headers=AUTH)
        assert response.content == body
        assert response.headers["X-Content-SHA256"] == digest(body)
        inventory["items"] = [{"title": "updated inventory"}]
        assert client.get(path, headers=AUTH).status_code == 409
        objects[key] = canonical_bytes(packet | {"date": "2026-12-15"})
        assert client.get(path, headers=AUTH).status_code == 503


def test_financial_day_completion_exact_selection_and_receipt(saved, monkeypatch):
    _, _, _, _, objects, reads = saved
    day = "2026-12-21"
    inventory = {"target_date": day, "source": "tdnet_timely_disclosure_list", "total_count": 0, "items": []}
    async def current(*args):
        return inventory
    monkeypatch.setattr(mod, "get_disclosures_by_date", current)
    sha = digest(canonical_bytes(inventory))
    binding = {"target_date": day, "eligibility_as_of": day, "scope": "current-tse-psg-v1", "inventory_sha256": sha}
    selection = dict(binding, schema_version="tdnet-original-selection-v1", eligibility_status="verified", inventory_target_count=0,
                     target_count=0, excluded_count=0, eligible_indices=[], excluded_indices=[], conflict_reserve_bytes=len(canonical_bytes({"conflict":True})),
                     targets_sha256=digest(b"[]"), excluded_sha256=digest(b"[]"))
    selection_body = canonical_bytes(selection)
    slot = f"{mod.PREFIX}/selections/v1/current-tse-psg-v1/{day}/{day}/{sha}"
    receipt_key = f"tdnet/financial-observations/v1/completed-scoped/v1/{day}/{sha}/{digest(selection_body)}/1.json"
    receipt = dict(binding, schema="tdnet-financial-observation-scoped-completion-v1", selection_sha256=digest(selection_body),
                   extractor_version="1", full_inventory_count=0, inventory_count=0, excluded_count=0, observations=0, generated_bytes=0)
    objects[slot+"/selection.json"] = selection_body
    objects[receipt_key] = canonical_bytes(receipt)
    path = f"/private/tdnet/source-originals/financial-day-completion/{day}/{day}/1"
    with TestClient(app) as client:
        assert client.get(path).status_code in (401,403)
        response = client.get(path, headers=AUTH)
        assert response.status_code == 200
        assert response.json() == {"completion": receipt, "selection": selection}
        assert response.headers["x-content-sha256"] == digest(response.content)
        objects.pop(receipt_key)
        assert client.get(path, headers=AUTH).status_code == 404
        objects[receipt_key] = canonical_bytes(receipt | {"inventory_count": 1})
        assert client.get(path, headers=AUTH).status_code == 503
        objects[slot+"/conflict.json"] = b'{"conflict":true}'
        assert client.get(path, headers=AUTH).status_code == 409
