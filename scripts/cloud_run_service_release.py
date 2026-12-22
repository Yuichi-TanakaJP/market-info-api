"""Protected automatic Market Info API service deployment, with verify-only Cloud Build mode."""

from __future__ import annotations

import argparse
import copy
import json
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

from scripts.cloud_run_image_release import (
    HOST,
    PROJECT,
    REGION,
    RELEASE,
    SOURCE,
    GateError,
    NoRedirect,
    _assert,
    _gcloud,
    _json,
    verify_build,
)

SERVICE = "market-info-api"
SOURCE_PACKAGE = "yuichi-tanakajp-market-info-api/market-info-api"
RELEASE_PACKAGE = SERVICE
TRIGGER = "cloudrun-market-info-api-asia-northeast1-Yuichi-TanakaJP-marmob"
TRIGGER_ID = "c3eddc6e-1c49-4c9c-b117-ce7403da0a39"
REPO_LINK = "projects/619599800912/locations/asia-northeast1/connections/connection-bu4r6dy/gitRepositoryLinks/Yuichi-TanakaJP-market-info-api"
GIT_URL = "https://github.com/Yuichi-TanakaJP/market-info-api.git"
MAIN_URL = f"https://developerconnect.googleapis.com/v1/{REPO_LINK}:fetchCommit?commitSha=refs%2Fheads%2Fmain&view=BASIC&fields=commit(sha)"
REVISIONS_URL = f"https://{REGION}-run.googleapis.com/apis/serving.knative.dev/v1/namespaces/{PROJECT}/revisions"
AR_URL = (
    f"https://artifactregistry.googleapis.com/v1/projects/{PROJECT}/locations/{REGION}/repositories"
)
KNOWN_MISSING = (
    Path(__file__).resolve().parents[1] / "deploy" / "cloud-run-known-missing-verification.json"
)
URL = f"https://{REGION}-run.googleapis.com/apis/serving.knative.dev/v1/namespaces/{PROJECT}/services/{SERVICE}"
LABELS = ("managed-by", "gcb-trigger-id", "gcb-trigger-region", "commit-sha", "gcb-build-id")


class ServiceClient:
    def __init__(self):
        self.token = _gcloud("auth", "print-access-token").strip()
        _assert(bool(self.token), "missing access token")
        self.opener = urllib.request.build_opener(NoRedirect())

    def request(self, body=None, *, dry_run=False):
        url = URL + ("?dryRun=all" if dry_run else "")
        request = urllib.request.Request(
            url,
            method="PUT" if body is not None else "GET",
            data=None if body is None else json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"},
        )
        try:
            with self.opener.open(request, timeout=60) as result:
                return json.load(result)
        except urllib.error.HTTPError as error:
            raise GateError(f"Cloud Run service HTTP {error.code}") from None
        except (OSError, ValueError):
            raise GateError("Cloud Run service response unavailable") from None

    def read(self, url, *, not_found=False):
        _assert(
            url == MAIN_URL or url.startswith((REVISIONS_URL + "/", AR_URL + "/")),
            "unexpected read endpoint",
        )
        request = urllib.request.Request(url, headers={"Authorization": f"Bearer {self.token}"})
        try:
            with self.opener.open(request, timeout=30) as result:
                return json.load(result)
        except urllib.error.HTTPError as error:
            if error.code == 404 and not_found:
                return None
            raise GateError(f"protected reference read HTTP {error.code}") from None
        except (OSError, ValueError):
            raise GateError("protected reference read unavailable") from None


def container(doc):
    rows = doc["spec"]["template"]["spec"]["containers"]
    _assert(len(rows) == 1 and isinstance(rows[0].get("image"), str), "one service image required")
    return rows[0]


def body(service):
    meta = service["metadata"]
    _assert(
        meta.get("name") == SERVICE and meta.get("uid") and meta.get("resourceVersion"),
        "service identity unavailable",
    )
    return {
        "apiVersion": service["apiVersion"],
        "kind": service["kind"],
        "metadata": {
            key: copy.deepcopy(meta[key])
            for key in ("name", "namespace", "labels", "annotations", "resourceVersion")
            if key in meta
        },
        "spec": copy.deepcopy(service["spec"]),
    }


def normalized(service):
    value = body(service)
    meta = value["metadata"]
    meta.pop("resourceVersion", None)
    for name in (
        "run.googleapis.com/operation-id",
        "serving.knative.dev/lastModifier",
        "run.googleapis.com/ingress-status",
        "run.googleapis.com/urls",
    ):
        meta.get("annotations", {}).pop(name, None)
    meta.get("labels", {}).pop("run.googleapis.com/lastUpdatedTime", None)
    value["spec"]["template"]["metadata"].pop("name", None)
    return value


def condition(resource, kind):
    return next(
        (
            row
            for row in resource.get("status", {}).get("conditions", [])
            if row.get("type") == kind
        ),
        {},
    )


def ready(service):
    metadata, status = service["metadata"], service["status"]
    _assert(
        type(metadata.get("generation")) is int
        and status.get("observedGeneration") == metadata["generation"]
        and condition(service, "Ready").get("status") == "True"
        and status.get("latestCreatedRevisionName")
        and status.get("latestReadyRevisionName"),
        "prior service reconciliation incomplete",
    )


def imported_revision(detail):
    ready_status = condition(detail, "Ready")
    container_status = condition(detail, "ContainerReady")
    _assert(
        ready_status.get("status") != "False" and container_status.get("status") != "False",
        "revision import failed",
    )
    return ready_status.get("status") == "True" and container_status.get("status") == "True"


def routes(service, *, status=False):
    source = service["status"] if status else service["spec"]
    rows = source["traffic"]
    result = []
    for row in rows:
        tag = row.get("tag", "")
        percent = row.get("percent", 0)
        name = row.get("revisionName")
        if not status and row.get("latestRevision") is True:
            name = service["status"]["latestReadyRevisionName"]
        _assert(
            isinstance(tag, str)
            and type(percent) is int
            and 0 <= percent <= 100
            and isinstance(name, str)
            and re.fullmatch(rf"{re.escape(SERVICE)}-[a-z0-9-]+", name),
            "invalid service traffic route",
        )
        if percent > 0:
            result.append(("", percent, name))
        if tag:
            result.append((tag, 0, name))
    _assert(
        len(result) == len(set(result)) and sum(row[1] for row in result) == 100,
        "incomplete or duplicate traffic route",
    )
    return sorted(result)


def protected_previous(client, service):
    status = service["status"]
    expected = routes(service)
    actual = routes(service, status=True)
    _assert(actual == expected, "desired and actual traffic differ")
    serving = {name for _, percent, name in actual if percent > 0}
    serving.add(status["latestReadyRevisionName"])
    serving.add(status["latestCreatedRevisionName"])
    names = serving | {name for tag, _, name in actual if tag}
    known = json.loads(KNOWN_MISSING.read_text(encoding="utf-8"))["revisions"]
    source = client.read(
        f"{AR_URL}/{SOURCE}?fields=name,format,cleanupPolicyDryRun,cleanupPolicies"
    )
    release = client.read(f"{AR_URL}/{RELEASE}?fields=name,format,cleanupPolicies,dockerConfig")
    for repo_name, repository in ((SOURCE, source), (RELEASE, release)):
        _assert(
            repository.get("name")
            == f"projects/{PROJECT}/locations/{REGION}/repositories/{repo_name}"
            and repository.get("format") == "DOCKER",
            "repository identity mismatch",
        )
    _assert(
        source.get("cleanupPolicyDryRun") is True
        and any(
            p.get("action") == "KEEP"
            and p.get("condition") == {"tagState": "TAGGED", "tagPrefixes": ["keep-ref-"]}
            for p in source.get("cleanupPolicies", {}).values()
        ),
        "source protection policy drift",
    )
    _assert(
        release.get("dockerConfig", {}).get("immutableTags") is True
        and not release.get("cleanupPolicies"),
        "release protection policy drift",
    )

    def check(name):
        revision = client.read(
            f"{REVISIONS_URL}/{name}?fields=metadata(name,labels),spec(containers(image)),status(conditions)"
        )
        labels = revision["metadata"]["labels"]
        _assert(
            revision["metadata"]["name"] == name
            and labels.get("serving.knative.dev/service") == SERVICE
            and labels.get("serving.knative.dev/serviceUid") == service["metadata"]["uid"],
            "rollback revision identity mismatch",
        )
        if (
            name == status["latestCreatedRevisionName"]
            and name != status["latestReadyRevisionName"]
        ):
            _assert(
                imported_revision(revision)
                and condition(revision, "Ready").get("reason") == "Retired"
                and condition(revision, "Active").get("status") == "False"
                and not any(target == name for _, _, target in actual),
                "prior latest-created revision import incomplete",
            )
        rows = revision["spec"]["containers"]
        _assert(len(rows) == 1, "rollback container count changed")
        image = rows[0]["image"]
        pattern = re.fullmatch(
            rf"{re.escape(HOST)}/(?P<repo>{SOURCE}|{RELEASE})/(?P<package>.+)@(?P<digest>sha256:[a-f0-9]{{64}})",
            image,
        )
        _assert(pattern is not None, "rollback image outside protected Market Info API scope")
        digest = pattern.group("digest")
        repo, package = pattern.group("repo"), pattern.group("package")
        _assert(
            package == (SOURCE_PACKAGE if repo == SOURCE else RELEASE_PACKAGE),
            "rollback image package mismatch",
        )
        entry = client.read(
            f"{AR_URL}/{repo}/dockerImages/{quote(package + '@' + digest, safe='')}?fields=uri,tags",
            not_found=True,
        )
        if entry is None:
            _assert(
                name not in serving
                and known.get(name)
                == {
                    "image": image,
                    "tags": sorted(tag for tag, _, target in actual if target == name and tag),
                },
                "required or newly missing revision image",
            )
            return name
        _assert(entry.get("uri") == image, "rollback image identity mismatch")
        if repo == SOURCE:
            _assert(
                f"keep-ref-{digest[7:]}" in entry.get("tags", []),
                "rollback image protection missing",
            )
        return None

    with ThreadPoolExecutor(max_workers=6) as executor:
        missing = [name for name in executor.map(check, sorted(names)) if name is not None]
    return {
        "known_missing_tagged_revisions": missing,
        "previous_routes": actual,
        "previous_ready_revision": status["latestReadyRevisionName"],
    }


def trusted_main(client):
    commit = client.read(MAIN_URL)["commit"]["sha"]
    _assert(
        isinstance(commit, str) and re.fullmatch(r"[a-f0-9]{40}", commit), "main commit unavailable"
    )
    return commit


def latest_trigger_build(client, build_id, commit, trigger, branch, location):
    _assert(
        trigger == TRIGGER
        and branch in ("", "main")
        and location == REGION
        and re.fullmatch(r"[a-f0-9]{40}", commit),
        "deployment must originate from the main trigger",
    )
    build = _json("builds", "describe", build_id, f"--project={PROJECT}", f"--region={REGION}")
    substitutions = build.get("substitutions", {})
    provenance = build.get("sourceProvenance", {}).get("resolvedGitSource", {})
    source = build.get("source", {}).get("developerConnectConfig", {})
    _assert(
        build.get("id") == build_id
        and build.get("buildTriggerId") == TRIGGER_ID
        and build.get("status") == "WORKING"
        and substitutions.get("COMMIT_SHA") == commit
        and source.get("gitRepositoryLink") == REPO_LINK
        and source.get("revision") == commit
        and provenance.get("revision") == commit
        and provenance.get("url") == GIT_URL,
        "build provenance mismatch",
    )
    rows = _json(
        "builds",
        "list",
        f"--project={PROJECT}",
        f"--region={REGION}",
        f"--filter=buildTriggerId={TRIGGER_ID}",
        "--sort-by=~createTime",
        "--limit=10",
    )
    _assert(rows and rows[0].get("id") == build_id, "a newer main deployment exists")
    _assert(trusted_main(client) == commit, "build source is not current main")


def run(client, *, mode, project, service, region, build_id, commit, trigger, branch, location):
    _assert(
        project == PROJECT
        and service == SERVICE
        and region == REGION
        and mode in {"verify-only", "apply"},
        "invalid service build target",
    )
    _assert(
        re.fullmatch(r"[a-f0-9-]{36}", build_id) and re.fullmatch(r"[a-f0-9]{40}", commit),
        "invalid build or commit id",
    )
    image = verify_build(RELEASE_PACKAGE, build_id)
    if mode == "apply":
        latest_trigger_build(client, build_id, commit, trigger, branch, location)
    before = client.request()
    ready(before)
    rollback = protected_previous(client, before)
    candidate = body(before)
    container(candidate)["image"] = image
    labels = dict(
        zip(
            LABELS,
            ("gcp-cloud-build-deploy-cloud-run", TRIGGER_ID, REGION, commit, build_id),
            strict=True,
        )
    )
    candidate["metadata"].setdefault("labels", {}).update(labels)
    meta = candidate["spec"]["template"].setdefault("metadata", {})
    meta.pop("name", None)
    meta.setdefault("labels", {}).update(labels)
    validated = client.request(candidate, dry_run=True)
    validated_body = normalized(validated)
    expected_body = normalized(
        {**candidate, "metadata": {**candidate["metadata"], "uid": before["metadata"]["uid"]}}
    )
    _assert(
        validated["metadata"]["uid"] == before["metadata"]["uid"]
        and validated_body == expected_body,
        "service dry-run changed unintended configuration",
    )
    fresh = client.request()
    _assert(
        fresh["metadata"]["uid"] == before["metadata"]["uid"]
        and fresh["metadata"]["resourceVersion"] == before["metadata"]["resourceVersion"],
        "service changed during verification",
    )
    ready(fresh)
    _assert(
        verify_build(RELEASE_PACKAGE, build_id) == image
        and protected_previous(client, fresh) == rollback,
        "image protection changed during verification",
    )
    if mode == "verify-only":
        _assert(
            client.request()["metadata"]["resourceVersion"]
            == before["metadata"]["resourceVersion"],
            "service changed during verification",
        )
        return {
            "outcome": "protected_service_dry_run_verified",
            "image": image,
            "traffic_preserved": True,
            "commit": commit,
            "trusted_main": trusted_main(client),
            **rollback,
        }
    latest_trigger_build(client, build_id, commit, trigger, branch, location)
    _assert(
        client.request()["metadata"]["resourceVersion"] == before["metadata"]["resourceVersion"],
        "service changed before deployment",
    )
    result = client.request(candidate)
    _assert(
        result["metadata"]["uid"] == before["metadata"]["uid"],
        "service replace response identity mismatch",
    )
    for _ in range(120):
        after = client.request()
        status = after["status"]
        revision = status.get("latestCreatedRevisionName")
        if (
            after["metadata"].get("generation", 0) > before["metadata"]["generation"]
            and status.get("observedGeneration") == after["metadata"]["generation"]
            and condition(after, "Ready").get("status") == "True"
            and revision
            and revision != before["status"]["latestCreatedRevisionName"]
        ):
            ready(after)
            _assert(routes(after) == routes(after, status=True), "traffic route readback mismatch")
            _assert(
                after["metadata"]["uid"] == before["metadata"]["uid"]
                and normalized(after) == expected_body
                and container(after)["image"] == image,
                "deployed service configuration mismatch",
            )
            detail = _json(
                "run",
                "revisions",
                "describe",
                revision,
                f"--project={PROJECT}",
                f"--region={REGION}",
            )
            _assert(
                detail["metadata"].get("name") == revision
                and detail["metadata"]["labels"].get("serving.knative.dev/service") == SERVICE
                and detail["metadata"]["labels"].get("serving.knative.dev/serviceUid")
                == before["metadata"]["uid"]
                and detail["spec"]["containers"][0]["image"] == image
                and detail["metadata"]["labels"].get("commit-sha") == commit,
                "created revision digest/commit mismatch",
            )
            active_percent = sum(
                row.get("percent", 0)
                for row in status.get("traffic", [])
                if row.get("revisionName") == revision
            )
            if imported_revision(detail) and (
                status["latestReadyRevisionName"] == revision
                or (
                    active_percent == 0
                    and condition(detail, "Ready").get("reason") == "Retired"
                    and condition(detail, "Active").get("status") == "False"
                    and not any(
                        tag and target == revision for tag, _, target in routes(after, status=True)
                    )
                )
            ):
                break
        time.sleep(5)
    else:
        raise GateError("service revision import pending; do not retry until verified")
    final = client.request()
    _assert(
        final["metadata"]["uid"] == before["metadata"]["uid"]
        and final["metadata"]["resourceVersion"] == after["metadata"]["resourceVersion"]
        and final["metadata"]["generation"] == after["metadata"]["generation"]
        and final["status"]["latestCreatedRevisionName"] == revision
        and normalized(final) == expected_body
        and routes(final, status=True) == routes(after, status=True),
        "service changed during revision readback",
    )
    return {
        "outcome": "protected_service_revision_ready"
        if after["status"]["latestReadyRevisionName"] == revision
        else "protected_service_revision_imported_retired",
        "image": image,
        "revision": revision,
        "commit": commit,
        **rollback,
        "active_traffic_percent": sum(
            row.get("percent", 0)
            for row in after["status"].get("traffic", [])
            if row.get("revisionName") == revision
        ),
    }


def main():
    parser = argparse.ArgumentParser()
    for key in (
        "mode",
        "project",
        "service",
        "region",
        "build-id",
        "commit",
        "trigger",
        "branch",
        "location",
    ):
        parser.add_argument("--" + key, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(run(ServiceClient(), **vars(args)), sort_keys=True))
    except (GateError, KeyError, TypeError, ValueError) as error:
        print(
            json.dumps(
                {
                    "outcome": "hold",
                    "reason": str(error)
                    if isinstance(error, GateError)
                    else "invalid service response",
                }
            )
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
