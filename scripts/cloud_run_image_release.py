"""Shared Cloud Run release controller v2. Plan is read-only; apply is image-only.

Canonical implementation: Stock Notes / scripts/cloud_run_image_release.py.
Market Info carries an identical reviewed copy so builds are self-contained.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

PROJECT = "market-info-api"
REGION = "asia-northeast1"
SOURCE = "cloud-run-source-deploy"
RELEASE = "cloud-run-release"
HOST = f"{REGION}-docker.pkg.dev/{PROJECT}"
RUN = f"https://run.googleapis.com/v2/projects/{PROJECT}/locations/{REGION}"
RUN_V1 = f"https://{REGION}-run.googleapis.com/apis/run.googleapis.com/v1/namespaces/{PROJECT}/jobs"
SCHEDULER = f"https://cloudscheduler.googleapis.com/v1/projects/{PROJECT}/locations"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
SLUG = re.compile(r"[a-z0-9]+(?:[._/-][a-z0-9]+)*")
CONFIG = Path(__file__).resolve().parents[1] / "deploy" / "cloud-run-release-jobs.json"
COORDINATED_JOBS = {
    "market-info-tdnet-producer": "market-info-producer",
    "market-info-jpx-listed-producer": "market-info-producer",
    "tdnet-shadow": "market-info-producer",
    "tdnet-shadow-package": "market-info-producer",
    "stock-notes-yutai-auto-preview": "stock-notes",
    "stock-notes-edinet-large-holding": "stock-notes",
}
COORDINATED_SCHEDULERS = {
    "market-info-tdnet-producer": "market-info-tdnet-producer-daily",
    "market-info-jpx-listed-producer": "market-info-jpx-listed-monthly",
    "stock-notes-edinet-large-holding": "stock-notes-edinet-large-holding",
}
# Immutable, observed terminal failures for the paused Stock Notes EDINET job.
EDINET_UNSTARTED_FAILURES = {
    "wmdcx": "f0f95886-673c-4b06-8817-61b71a856220",
    "fc5sd": "e9f4384c-956a-4a71-9426-760c1dd06b11",
    "7l7x9": "3d0c0b14-ef85-4ce7-8112-cd3592605fff",
    "j6z8q": "34004e71-8b4f-44a8-aa8a-554e046d4356",
    "7c768": "cc8f60b7-d25e-4498-b907-c9e8e0de5798",
    "8pv2f": "ddd898b2-8785-4dce-8458-f88bbb237a78",
    "sjstr": "a23dc321-ec0f-489f-85e2-7c5375a10fd9",
    "gcv4d": "95c96830-47d2-42a4-8f3a-495273059146",
    "kbdl8": "5119d518-7ceb-4065-a6a8-ea9939b90f58",
    "cjx4j": "4a7ff2eb-3de5-4ce2-8062-2ffdcaa5822f",
    "6zwnh": "ca9c02f3-7cb3-490a-890c-fedab638c988",
    "df56j": "1f4b652a-bbb2-4f31-909e-fec40954146f",
    "2zhvh": "2590c525-cbd9-44ad-afd5-8ef40b70a670",
}
MUTABLE_FIELDS = (
    "name",
    "labels",
    "annotations",
    "client",
    "clientVersion",
    "launchStage",
    "binaryAuthorization",
    "template",
)


class GateError(RuntimeError):
    pass


def _assert(condition, message):
    if not condition:
        raise GateError(message)


def _gcloud(*args):
    executable = shutil.which("gcloud.cmd") or shutil.which("gcloud")
    _assert(executable, "gcloud unavailable")
    try:
        result = subprocess.run(
            [executable, *args],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise GateError("gcloud unavailable or timed out") from None
    _assert(result.returncode == 0, f"gcloud {args[0]} {args[1]} failed")
    return result.stdout


def _json(*args):
    return json.loads(_gcloud(*args, "--format=json"))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class RunClient:
    def __init__(self):
        self.token = _gcloud("auth", "print-access-token").strip()
        _assert(bool(self.token), "missing access token")
        self.opener = urllib.request.build_opener(NoRedirect())

    def request(self, path, body=None):
        _assert(
            path.startswith((RUN + "/", RUN_V1 + "/"))
            or (
                body is None
                and (
                    path == SCHEDULER
                    or path.startswith((SCHEDULER + "/", SCHEDULER + "?"))
                )
            ),
            "unexpected API path",
        )
        request = urllib.request.Request(
            path,
            method=("PUT" if path.startswith(RUN_V1 + "/") else "PATCH")
            if body is not None
            else "GET",
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Authorization": "Bearer " + self.token,
                "Content-Type": "application/json",
            },
        )
        try:
            with self.opener.open(request, timeout=30) as response:
                return json.load(response)
        except urllib.error.HTTPError as error:
            raise GateError(f"Cloud Run HTTP {error.code}") from None
        except (OSError, ValueError):
            raise GateError("Cloud Run response unavailable") from None


def digest_of(ref):
    data = _json(
        "artifacts", "docker", "images", "describe", ref, f"--project={PROJECT}"
    )
    summary = data.get("image_summary", data.get("imageSummary", {}))
    digest = summary.get("digest", data.get("digest"))
    _assert(
        isinstance(digest, str) and DIGEST.fullmatch(digest), "image digest unavailable"
    )
    return digest


def repository(name):
    result = _json(
        "artifacts",
        "repositories",
        "describe",
        name,
        f"--project={PROJECT}",
        f"--location={REGION}",
    )
    _assert(
        result.get("name")
        == f"projects/{PROJECT}/locations/{REGION}/repositories/{name}"
        and result.get("format") == "DOCKER",
        "repository identity mismatch",
    )
    return result


def verify_release(package, digest):
    _assert(
        SLUG.fullmatch(package) and DIGEST.fullmatch(digest), "invalid release identity"
    )
    repo = repository(RELEASE)
    _assert(
        repo.get("dockerConfig", {}).get("immutableTags") is True
        and not repo.get("cleanupPolicies"),
        "release repository protection drift",
    )
    ref = f"{HOST}/{RELEASE}/{package}@{digest}"
    _assert(digest_of(ref) == digest, "release digest mismatch")
    return ref


def verify_build(package, tag):
    _assert(
        SLUG.fullmatch(package) and re.fullmatch(r"[A-Za-z0-9_-]{8,128}", tag),
        "invalid build identity",
    )
    _assert(tag.lower() != "latest", "mutable latest prohibited")
    return verify_release(package, digest_of(f"{HOST}/{RELEASE}/{package}:{tag}"))


def verify_source(package, digest):
    repo = repository(SOURCE)
    policies = repo.get("cleanupPolicies", {})
    _assert(repo.get("cleanupPolicyDryRun") is True, "source clean-up is active")
    _assert(
        any(
            p.get("action") == "KEEP"
            and p.get("condition")
            == {"tagState": "TAGGED", "tagPrefixes": ["keep-ref-"]}
            for p in policies.values()
        ),
        "source Keep rule missing",
    )
    prefix = f"{HOST}/{SOURCE}/{package}"
    _assert(
        digest_of(f"{prefix}@{digest}") == digest
        and digest_of(f"{prefix}:keep-ref-{digest[7:]}") == digest,
        "rollback protection missing",
    )


def config(job, *, relocate=False):
    data = json.loads(CONFIG.read_text(encoding="utf-8"))
    _assert(data.get("schema") == "cloud-run-release-v2", "invalid policy version")
    rule = data.get("jobs", {}).get(job)
    _assert(
        isinstance(rule, dict)
        and rule.get("mode")
        == ("same-digest-only" if relocate else "manual-read-only"),
        "job not approved for pilot",
    )
    _assert(
        SLUG.fullmatch(rule["package"]) and DIGEST.fullmatch(rule["digest"]),
        "invalid policy image",
    )
    if relocate:
        _assert(
            rule["source_ref"] == f"{HOST}/{SOURCE}/{rule['package']}@{rule['digest']}",
            "relocation requires canonical pinned source",
        )
        scheduler = rule["scheduler"]
        _assert(
            scheduler is None
            or (
                isinstance(scheduler, dict)
                and set(scheduler) == {"name", "sha256"}
                and re.fullmatch(
                    rf"projects/{PROJECT}/locations/[a-z]+-[a-z]+[0-9]+/jobs/[A-Za-z0-9_-]+",
                    scheduler["name"],
                )
                and re.fullmatch(r"[a-f0-9]{64}", scheduler["sha256"])
            ),
            "invalid relocation scheduler policy",
        )
    return rule


def editable(job):
    return {key: copy.deepcopy(job[key]) for key in MUTABLE_FIELDS if key in job}


def container(job):
    containers = job["template"]["template"]["containers"]
    _assert(
        isinstance(containers, list) and len(containers) == 1,
        "single container required",
    )
    _assert(isinstance(containers[0].get("image"), str), "image not found")
    return containers[0]


def fingerprint(job):
    body = editable(job)
    container(body).pop("image")
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def pages(client, url, field):
    seen = set()
    token = ""
    rows = []
    for _ in range(20):
        page = client.request(
            url + ("&pageToken=" + quote(token, safe="") if token else "")
        )
        result = page.get(field, [])
        _assert(isinstance(result, list), "invalid inventory page")
        rows.extend(result)
        token = page.get("nextPageToken", "")
        if not token:
            return rows
        _assert(
            isinstance(token, str) and token not in seen and result,
            "incomplete inventory listing",
        )
        seen.add(token)
    raise GateError("inventory page limit")


def check_idle(client, name, expected_scheduler=None, *, require_paused=False):
    _assert(
        not require_paused or expected_scheduler is not None,
        "paused scheduler required",
    )
    fields = "name,completionTime"
    known_failures = require_paused and name == "stock-notes-edinet-large-holding"
    if known_failures:
        fields += (
            ",uid,startTime,runningCount,succeededCount,failedCount,cancelledCount,"
            "retriedCount,reconciling,conditions(type,state)"
        )
    rows = pages(
        client,
        f"{RUN}/jobs/{name}/executions?pageSize=100&fields=executions({fields}),nextPageToken",
        "executions",
    )
    if known_failures:
        prefix = f"projects/{PROJECT}/locations/{REGION}/jobs/{name}/executions/{name}-"
        missing = {}
        for row in rows:
            identity = row.get("name")
            _assert(isinstance(identity, str) and identity.startswith(prefix), "execution identity mismatch")
            if row.get("completionTime"):
                continue
            suffix = identity.removeprefix(prefix)
            _assert(
                suffix not in missing
                and suffix in EDINET_UNSTARTED_FAILURES
                and EDINET_UNSTARTED_FAILURES[suffix] == row.get("uid")
                and not row.get("startTime")
                and not row.get("reconciling")
                and all(row.get(field, 0) == 0 for field in (
                    "runningCount", "succeededCount", "failedCount", "cancelledCount", "retriedCount"
                ))
                and row.get("conditions") == [{"type": "Completed", "state": "CONDITION_FAILED"}],
                "active or indeterminate execution",
            )
            missing[suffix] = row["uid"]
        _assert(missing == EDINET_UNSTARTED_FAILURES, "terminal history changed")
        for suffix in missing:
            tasks = pages(
                client, f"{RUN}/jobs/{name}/executions/{name}-{suffix}/tasks?pageSize=100&fields=tasks(name),nextPageToken", "tasks"
            )
            _assert(not tasks, "historical execution has tasks")
    else:
        _assert(
            all(row.get("name") and row.get("completionTime") for row in rows),
            "active or indeterminate execution",
        )
    locations = pages(client, SCHEDULER + "?pageSize=100", "locations")
    names = [location["locationId"] for location in locations]
    _assert(
        names
        and len(names) == len(set(names))
        and REGION in names
        and all(re.fullmatch(r"[a-z]+-[a-z]+[0-9]+", location) for location in names),
        "scheduler locations incomplete",
    )

    def targets(region):
        return pages(
            client,
            f"{SCHEDULER}/{region}/jobs?pageSize=100&fields=jobs(name,httpTarget(uri)),nextPageToken",
            "jobs",
        )

    matches = []
    with ThreadPoolExecutor(max_workers=6) as executor:
        for jobs in executor.map(targets, names):
            matches.extend(
                item
                for item in jobs
                if re.search(
                    r"/jobs/" + re.escape(name) + r":run(?:$|\?)",
                    item.get("httpTarget", {}).get("uri", ""),
                )
            )
    if expected_scheduler is None:
        _assert(not matches, "scheduler target exists")
    else:
        _assert(
            len(matches) == 1
            and matches[0].get("name") == expected_scheduler["name"]
            and matches[0].get("httpTarget", {}).get("uri")
            in (f"{RUN}/jobs/{name}:run", f"{RUN_V1}/{name}:run"),
            "relocation scheduler configuration changed",
        )
        scheduler_path = expected_scheduler["name"].split("/locations/", 1)[1]
        actual = client.request(
            f"{SCHEDULER}/{scheduler_path}"
            "?fields=name,state,schedule,timeZone,httpTarget,retryConfig,attemptDeadline"
        )
        _assert(
            actual.get("name") == expected_scheduler["name"]
            and actual.get("httpTarget", {}).get("uri")
            == matches[0]["httpTarget"]["uri"]
            and plan_hash(actual) == expected_scheduler["sha256"],
            "relocation scheduler configuration changed",
        )
        _assert(
            not require_paused or actual.get("state") == "PAUSED",
            "coordinated scheduler is not paused",
        )


def assert_reconciled(job, name):
    _assert(
        not {"runExecutionToken", "startExecutionToken"}.intersection(job),
        "execution token in v2 job",
    )
    _assert(
        job.get("name") == f"projects/{PROJECT}/locations/{REGION}/jobs/{name}"
        and isinstance(job.get("uid"), str)
        and job["uid"]
        and isinstance(job.get("etag"), str)
        and job["etag"]
        and isinstance(job.get("generation"), str)
        and job["generation"].isdigit()
        and job["generation"] == job.get("observedGeneration")
        and not job.get("reconciling")
        and job.get("terminalCondition", {}).get("state") == "CONDITION_SUCCEEDED",
        "job identity or reconciliation mismatch",
    )


def v1_body(job, name):
    metadata = job["metadata"]
    _assert(
        not {"runExecutionToken", "startExecutionToken"}.intersection(job["spec"]),
        "execution token in v1 job spec",
    )
    _assert(
        metadata.get("name") == name
        and metadata.get("uid")
        and isinstance(metadata.get("resourceVersion"), str)
        and bool(metadata["resourceVersion"]),
        "v1 job identity or version unavailable",
    )
    body = {key: copy.deepcopy(job[key]) for key in ("apiVersion", "kind", "spec")}
    body["metadata"] = {
        key: copy.deepcopy(metadata[key])
        for key in ("name", "namespace", "labels", "annotations", "resourceVersion")
        if key in metadata
    }
    return body


def v1_container(job):
    containers = job["spec"]["template"]["spec"]["template"]["spec"]["containers"]
    _assert(
        len(containers) == 1 and isinstance(containers[0].get("image"), str),
        "v1 single container required",
    )
    return containers[0]


def v1_fingerprint(job, name):
    body = v1_body(job, name)
    body["metadata"].pop("resourceVersion")
    # Google sets these metadata fields on an otherwise identical dry-run and replace.
    body["metadata"].get("annotations", {}).pop("run.googleapis.com/operation-id", None)
    body["metadata"].get("annotations", {}).pop("run.googleapis.com/lastModifier", None)
    body["metadata"].get("labels", {}).pop("run.googleapis.com/lastUpdatedTime", None)
    v1_container(body).pop("image")
    return plan_hash(body)


def plan_hash(plan):
    return hashlib.sha256(
        json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def coordinated_scheduler(name, sha256):
    _assert(name in COORDINATED_SCHEDULERS, "job has no coordinated scheduler")
    _assert(
        isinstance(sha256, str) and re.fullmatch(r"[a-f0-9]{64}", sha256),
        "approved paused scheduler fingerprint required",
    )
    return {
        "name": f"projects/{PROJECT}/locations/{REGION}/jobs/{COORDINATED_SCHEDULERS[name]}",
        "sha256": sha256,
    }


def plan(
    client,
    name,
    *,
    rollback=False,
    candidate=None,
    coordination_ref=None,
    relocate=False,
    paused_scheduler_sha256=None,
):
    coordinated = candidate is not None
    _assert(not (coordinated and relocate), "relocation cannot use a candidate")
    if coordinated and name == "stock-notes-edinet-large-holding":
        _assert(paused_scheduler_sha256 is not None, "paused scheduler evidence required")
    _assert(
        paused_scheduler_sha256 is None or coordinated,
        "paused scheduler only allowed for coordinated candidate",
    )
    paused_scheduler = (
        coordinated_scheduler(name, paused_scheduler_sha256)
        if paused_scheduler_sha256 is not None
        else None
    )
    if relocate:
        _assert(
            isinstance(coordination_ref, str)
            and re.fullmatch(r"[A-Za-z0-9._:/#-]{8,240}", coordination_ref),
            "relocation coordination reference required",
        )
    if coordinated:
        _assert(
            name in COORDINATED_JOBS,
            "job not approved for coordinated image change",
        )
        _assert(
            isinstance(coordination_ref, str)
            and re.fullmatch(r"[A-Za-z0-9._:/#-]{8,240}", coordination_ref),
            "coordinated release evidence reference required",
        )
        package = COORDINATED_JOBS[name]
        prefix = f"{HOST}/{RELEASE}/{package}@"
        rollback_prefix = f"{HOST}/{SOURCE}/{package}@"
        if (
            rollback
            and isinstance(candidate, str)
            and candidate.startswith(rollback_prefix)
        ):
            prefix = rollback_prefix
        _assert(
            isinstance(candidate, str)
            and candidate.startswith(prefix)
            and DIGEST.fullmatch(candidate[len(prefix) :]),
            "candidate must be approved package digest",
        )
    else:
        rule = config(name, relocate=True) if relocate else config(name)
    job = client.request(f"{RUN}/jobs/{name}")
    assert_reconciled(job, name)
    source_v1 = client.request(f"{RUN_V1}/{name}")
    meta = source_v1["metadata"]
    _assert(
        meta.get("uid") == job["uid"]
        and str(meta.get("generation")) == job["generation"]
        and v1_container(source_v1)["image"] == container(job)["image"],
        "v1/v2 job snapshot mismatch",
    )
    old = container(job)["image"]
    if coordinated:
        source_prefix = f"{HOST}/{SOURCE}/{package}"
        release_prefix = f"{HOST}/{RELEASE}/{package}"
        _assert(
            old.startswith(
                (
                    source_prefix + "@",
                    release_prefix + "@",
                )
            ),
            "current image must be an exact protected package digest",
        )
        _assert(
            DIGEST.fullmatch(old.rsplit("@", 1)[-1]),
            "current image must be a canonical digest",
        )
        old_digest = digest_of(old)
        _assert(old.endswith("@" + old_digest), "current digest mismatch")
        if old.startswith(source_prefix + "@"):
            verify_source(package, old_digest)
            old_protected_ref = f"{source_prefix}@{old_digest}"
        else:
            old_protected_ref = verify_release(package, old_digest)
        if prefix == rollback_prefix:
            verify_source(package, candidate[len(prefix) :])
            new = candidate
        else:
            new = verify_release(package, candidate[len(prefix) :])
        _assert(
            new == candidate and new != old, "candidate identity unchanged or invalid"
        )
    else:
        release_ref = f"{HOST}/{RELEASE}/{rule['package']}@{rule['digest']}"
        pinned_source = f"{HOST}/{SOURCE}/{rule['package']}@{rule['digest']}"
        _assert(
            old
            in ((release_ref,) if rollback else (rule["source_ref"], pinned_source)),
            "job source reference changed",
        )
        expected_prefix = f"{HOST}/{SOURCE}/{rule['package']}"
        _assert(
            rollback or old.startswith((expected_prefix + "@", expected_prefix + ":")),
            "source package mismatch",
        )
        _assert(digest_of(old) == rule["digest"], "source digest changed")
        verify_source(rule["package"], rule["digest"])
        protected_release = verify_release(rule["package"], rule["digest"])
        new = f"{expected_prefix}@{rule['digest']}" if rollback else protected_release
    if relocate:
        check_idle(client, name, rule["scheduler"])
    elif paused_scheduler is not None:
        check_idle(client, name, paused_scheduler, require_paused=True)
    else:
        check_idle(client, name)
    intended = {
        "job": name,
        "direction": ("coordinated-rollback" if rollback else "coordinated-promote")
        if coordinated
        else ("rollback" if rollback else "promote"),
        "uid": job["uid"],
        "old": old,
        "new": new,
        "etag": job["etag"],
        "generation": job["generation"],
        "config_sha256": fingerprint(job),
        "resource_version": meta["resourceVersion"],
        "v1_config_sha256": v1_fingerprint(source_v1, name),
        "execution_count": job.get("executionCount", 0),
        "latest_execution": job.get("latestCreatedExecution", {}).get("name"),
    }
    _assert(
        type(intended["execution_count"]) is int
        and intended["execution_count"] >= 0
        and (
            intended["latest_execution"] is None
            or isinstance(intended["latest_execution"], str)
        ),
        "invalid execution identity",
    )
    if coordinated:
        intended.update(
            old_digest=old_digest,
            old_protected_ref=old_protected_ref,
            coordination_ref=coordination_ref,
        )
    if paused_scheduler is not None:
        intended["paused_scheduler"] = paused_scheduler
        if name == "stock-notes-edinet-large-holding":
            intended["terminal_unstarted_sha256"] = plan_hash(EDINET_UNSTARTED_FAILURES)
    if relocate:
        intended.update(
            direction="relocate-rollback" if rollback else "relocate-promote",
            coordination_ref=coordination_ref,
            scheduler=rule["scheduler"],
        )
    return job, {**intended, "plan_sha256": plan_hash(intended)}


def apply(
    client,
    name,
    expected_plan,
    *,
    rollback=False,
    candidate=None,
    coordination_ref=None,
    relocate=False,
    paused_scheduler_sha256=None,
):
    before, intended = plan(
        client,
        name,
        rollback=rollback,
        candidate=candidate,
        coordination_ref=coordination_ref,
        relocate=relocate,
        paused_scheduler_sha256=paused_scheduler_sha256,
    )
    _assert(intended["plan_sha256"] == expected_plan, "approved plan changed")
    original_v1 = client.request(f"{RUN_V1}/{name}")
    _assert(
        original_v1["metadata"]["resourceVersion"] == intended["resource_version"]
        and v1_fingerprint(original_v1, name) == intended["v1_config_sha256"]
        and v1_container(original_v1)["image"] == intended["old"],
        "v1 snapshot changed",
    )
    body = v1_body(original_v1, name)
    v1_container(body)["image"] = intended["new"]
    validated = client.request(f"{RUN_V1}/{name}?dryRun=all", body)
    _assert(
        validated["metadata"]["uid"] == before["uid"]
        and v1_container(validated)["image"] == intended["new"]
        and v1_fingerprint(validated, name) == intended["v1_config_sha256"],
        "dry-run candidate config mismatch",
    )
    fresh, current = plan(
        client,
        name,
        rollback=rollback,
        candidate=candidate,
        coordination_ref=coordination_ref,
        relocate=relocate,
        paused_scheduler_sha256=paused_scheduler_sha256,
    )
    _assert(
        current == intended and fresh["etag"] == before["etag"],
        "job changed after dry-run",
    )
    returned = client.request(f"{RUN_V1}/{name}", body)
    _assert(
        returned["metadata"]["uid"] == before["uid"]
        and v1_container(returned)["image"] == intended["new"],
        "update response mismatch; reconcile manually",
    )
    for _ in range(60):
        viewed = client.request(f"{RUN}/jobs/{name}")
        if not viewed.get("reconciling") and viewed.get("generation") == viewed.get(
            "observedGeneration"
        ):
            break
        time.sleep(2)
    else:
        raise GateError("update result pending; reconcile manually")
    after = client.request(f"{RUN}/jobs/{name}")
    assert_reconciled(after, name)
    _assert(
        after.get("uid") == before["uid"]
        and container(after)["image"] == intended["new"]
        and fingerprint(after) == intended["config_sha256"]
        and int(after["generation"]) > int(before["generation"])
        and after["etag"] != before["etag"]
        and after.get("executionCount", 0) == intended["execution_count"]
        and after.get("latestCreatedExecution", {}).get("name")
        == intended["latest_execution"],
        "readback mismatch; reconcile manually",
    )
    final_v1 = client.request(f"{RUN_V1}/{name}")
    _assert(
        final_v1["metadata"]["uid"] == before["uid"]
        and str(final_v1["metadata"]["generation"]) == after["generation"]
        and v1_container(final_v1)["image"] == intended["new"]
        and v1_fingerprint(final_v1, name) == intended["v1_config_sha256"],
        "v1 readback mismatch; reconcile manually",
    )
    if relocate:
        check_idle(client, name, intended["scheduler"])
    elif "paused_scheduler" in intended:
        check_idle(client, name, intended["paused_scheduler"], require_paused=True)
    else:
        check_idle(client, name)
    final = client.request(f"{RUN}/jobs/{name}")
    _assert(
        final.get("etag") == after["etag"]
        and final.get("executionCount", 0) == intended["execution_count"]
        and final.get("latestCreatedExecution", {}).get("name")
        == intended["latest_execution"],
        "concurrent change after readback",
    )
    return {
        **intended,
        "outcome": "image_updated_not_executed",
        "new_generation": after["generation"],
        "new_etag": after["etag"],
        "new_resource_version": final_v1["metadata"]["resourceVersion"],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode",
        choices=(
            "plan",
            "apply",
            "rollback-plan",
            "rollback-apply",
            "preflight-build",
            "verify-build",
            "candidate-plan",
            "candidate-apply",
            "candidate-rollback-plan",
            "candidate-rollback-apply",
            "relocate-plan",
            "relocate-apply",
            "relocate-rollback-plan",
            "relocate-rollback-apply",
        ),
        default="plan",
    )
    parser.add_argument("--job")
    parser.add_argument("--confirm-job")
    parser.add_argument("--expected-plan-sha256")
    parser.add_argument("--project")
    parser.add_argument("--package")
    parser.add_argument("--tag")
    parser.add_argument("--candidate-image")
    parser.add_argument("--coordination-ref")
    parser.add_argument("--paused-scheduler-sha256")
    args = parser.parse_args()
    try:
        _assert(
            args.paused_scheduler_sha256 is None or args.mode.startswith("candidate-"),
            "paused scheduler fingerprint only for candidate operations",
        )
        if args.mode == "preflight-build":
            _assert(args.project == PROJECT, "unexpected build project")
            release_repo = repository(RELEASE)
            _assert(
                release_repo.get("dockerConfig", {}).get("immutableTags") is True
                and not release_repo.get("cleanupPolicies"),
                "release repository protection drift",
            )
            print(json.dumps({"outcome": "protected_build_preflight"}))
        elif args.mode == "verify-build":
            _assert(args.package and args.tag, "build package/tag required")
            print(json.dumps({"image": verify_build(args.package, args.tag)}))
        else:
            _assert(
                args.job and re.fullmatch(r"[a-z][a-z0-9-]{0,62}", args.job),
                "job required",
            )
            client = RunClient()
            coordinated = args.mode.startswith("candidate-")
            relocate = args.mode.startswith("relocate-")
            _assert(
                bool(args.candidate_image) == coordinated
                and bool(args.coordination_ref) == (coordinated or relocate),
                "candidate required only for candidate operations; coordination required for candidate or relocation operations",
            )
            if args.mode in (
                "plan",
                "rollback-plan",
                "candidate-plan",
                "candidate-rollback-plan",
                "relocate-plan",
                "relocate-rollback-plan",
            ):
                print(
                    json.dumps(
                        plan(
                            client,
                            args.job,
                            rollback=args.mode
                            in (
                                "rollback-plan",
                                "candidate-rollback-plan",
                                "relocate-rollback-plan",
                            ),
                            candidate=args.candidate_image,
                            coordination_ref=args.coordination_ref,
                            relocate=relocate,
                            paused_scheduler_sha256=args.paused_scheduler_sha256,
                        )[1],
                        sort_keys=True,
                    )
                )
            else:
                _assert(
                    args.confirm_job == args.job
                    and args.expected_plan_sha256
                    and re.fullmatch(r"[a-f0-9]{64}", args.expected_plan_sha256),
                    "explicit approved plan required",
                )
                print(
                    json.dumps(
                        apply(
                            client,
                            args.job,
                            args.expected_plan_sha256,
                            rollback=args.mode
                            in (
                                "rollback-apply",
                                "candidate-rollback-apply",
                                "relocate-rollback-apply",
                            ),
                            candidate=args.candidate_image,
                            coordination_ref=args.coordination_ref,
                            relocate=relocate,
                            paused_scheduler_sha256=args.paused_scheduler_sha256,
                        ),
                        sort_keys=True,
                    )
                )
    except (GateError, KeyError, TypeError, ValueError) as error:
        print(
            json.dumps(
                {
                    "outcome": "hold",
                    "reason": str(error)
                    if isinstance(error, GateError)
                    else "invalid response or policy",
                }
            )
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
