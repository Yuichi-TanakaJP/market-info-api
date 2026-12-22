from copy import deepcopy

import pytest

from scripts import cloud_run_service_release as mod

D = "sha256:" + "a" * 64
IMAGE = f"{mod.HOST}/{mod.RELEASE}/market-info-api@{D}"


def service():
    return {
        "apiVersion": "serving.knative.dev/v1",
        "kind": "Service",
        "metadata": {
            "name": mod.SERVICE,
            "namespace": mod.PROJECT,
            "uid": "uid",
            "resourceVersion": "rv1",
            "generation": 1,
            "labels": {},
            "annotations": {},
        },
        "spec": {
            "traffic": [
                {"revisionName": "market-info-api-old", "percent": 100},
                {"revisionName": "market-info-api-test", "tag": "uat"},
            ],
            "template": {
                "metadata": {"labels": {}},
                "spec": {
                    "containers": [
                        {
                            "image": "old",
                            "env": [
                                {
                                    "name": "API_KEY",
                                    "valueFrom": {
                                        "secretKeyRef": {"name": "fake", "key": "latest"}
                                    },
                                }
                            ],
                        }
                    ]
                },
            },
        },
        "status": {
            "observedGeneration": 1,
            "conditions": [{"type": "Ready", "status": "True"}],
            "latestReadyRevisionName": "market-info-api-old",
            "latestCreatedRevisionName": "market-info-api-old",
            "traffic": [
                {"revisionName": "market-info-api-old", "percent": 100},
                {"revisionName": "market-info-api-test", "tag": "uat"},
            ],
        },
    }


ARGS = {
    "project": mod.PROJECT,
    "service": mod.SERVICE,
    "region": mod.REGION,
    "build_id": "11111111-1111-1111-1111-111111111111",
    "commit": "a" * 40,
    "trigger": mod.TRIGGER,
    "branch": "main",
    "location": mod.REGION,
}


class Fake:
    def __init__(self, *, drift=False, bad_dry=False):
        self.before = service()
        self.actual = deepcopy(self.before)
        self.calls = []
        self.drift = drift
        self.bad_dry = bad_dry
        self.reads = 0

    def request(self, body=None, *, dry_run=False):
        self.calls.append((body, dry_run))
        if body is None:
            self.reads += 1
            if self.drift and self.reads > 1:
                self.actual["metadata"]["resourceVersion"] = "changed"
            return deepcopy(self.actual)
        value = deepcopy(body)
        value["metadata"]["uid"] = self.before["metadata"]["uid"]
        if dry_run:
            if self.bad_dry:
                value["spec"]["traffic"] = []
            return value
        assert body["metadata"]["resourceVersion"] == "rv1"
        value["metadata"].update(resourceVersion="rv2", generation=2)
        value["status"] = deepcopy(self.before["status"])
        value["status"].update(
            observedGeneration=2,
            latestReadyRevisionName="market-info-api-new",
            latestCreatedRevisionName="market-info-api-new",
        )
        self.actual = value
        return value


def dependencies(monkeypatch):
    monkeypatch.setattr(mod, "verify_build", lambda *_: IMAGE)
    monkeypatch.setattr(
        mod,
        "protected_previous",
        lambda *_: {"known_missing_tagged_revisions": [], "previous_routes": []},
    )
    monkeypatch.setattr(mod, "trusted_main", lambda *_: ARGS["commit"])
    monkeypatch.setattr(mod, "latest_trigger_build", lambda *_: None)
    monkeypatch.setattr(
        mod,
        "_json",
        lambda *_: {
            "metadata": {
                "name": "market-info-api-new",
                "labels": {
                    "commit-sha": ARGS["commit"],
                    "serving.knative.dev/service": mod.SERVICE,
                    "serving.knative.dev/serviceUid": "uid",
                },
            },
            "spec": {"containers": [{"image": IMAGE}]},
            "status": {
                "conditions": [
                    {"type": "Ready", "status": "True"},
                    {"type": "ContainerReady", "status": "True"},
                ]
            },
        },
    )


def test_verify_only_performs_no_persisting_mutation(monkeypatch):
    dependencies(monkeypatch)
    client = Fake()
    result = mod.run(client, mode="verify-only", **ARGS)
    assert result["outcome"] == "protected_service_dry_run_verified"
    assert all(body is None or dry for body, dry in client.calls)
    assert client.actual == client.before


def test_apply_preserves_traffic_and_uses_resource_version(monkeypatch):
    dependencies(monkeypatch)
    client = Fake()
    result = mod.run(client, mode="apply", **ARGS)
    assert result["revision"] == "market-info-api-new"
    assert result["active_traffic_percent"] == 0
    assert client.actual["spec"]["traffic"] == client.before["spec"]["traffic"]
    assert (
        client.actual["spec"]["template"]["spec"]["containers"][0]["env"]
        == client.before["spec"]["template"]["spec"]["containers"][0]["env"]
    )


@pytest.mark.parametrize("drift,bad_dry", [(True, False), (False, True)])
def test_concurrent_change_or_dry_run_mismatch_refuses_apply(monkeypatch, drift, bad_dry):
    dependencies(monkeypatch)
    client = Fake(drift=drift, bad_dry=bad_dry)
    with pytest.raises(mod.GateError):
        mod.run(client, mode="apply", **ARGS)
    assert all(body is None or dry for body, dry in client.calls)


def test_main_trigger_validation(monkeypatch):
    monkeypatch.setattr(
        mod,
        "_json",
        lambda *args: (
            []
            if args[1] == "list"
            else {
                "id": ARGS["build_id"],
                "buildTriggerId": mod.TRIGGER_ID,
                "status": "WORKING",
                "substitutions": {"COMMIT_SHA": ARGS["commit"], "BRANCH_NAME": "main"},
                "source": {
                    "developerConnectConfig": {
                        "gitRepositoryLink": mod.REPO_LINK,
                        "revision": ARGS["commit"],
                    }
                },
                "sourceProvenance": {
                    "resolvedGitSource": {"url": mod.GIT_URL, "revision": ARGS["commit"]}
                },
            }
        ),
    )
    with pytest.raises(mod.GateError, match="newer main"):
        mod.latest_trigger_build(
            None, ARGS["build_id"], ARGS["commit"], ARGS["trigger"], "main", mod.REGION
        )


def test_mismatched_source_provenance_is_rejected(monkeypatch):
    monkeypatch.setattr(
        mod,
        "_json",
        lambda *_: {
            "id": ARGS["build_id"],
            "buildTriggerId": mod.TRIGGER_ID,
            "status": "WORKING",
            "substitutions": {"COMMIT_SHA": ARGS["commit"]},
            "source": {
                "developerConnectConfig": {
                    "gitRepositoryLink": mod.REPO_LINK,
                    "revision": ARGS["commit"],
                }
            },
            "sourceProvenance": {"resolvedGitSource": {"url": mod.GIT_URL, "revision": "b" * 40}},
        },
    )
    with pytest.raises(mod.GateError, match="provenance mismatch"):
        mod.latest_trigger_build(
            None, ARGS["build_id"], ARGS["commit"], mod.TRIGGER, "", mod.REGION
        )


def test_new_main_commit_blocks_old_trigger(monkeypatch):
    monkeypatch.setattr(
        mod,
        "_json",
        lambda *args: (
            [{"id": ARGS["build_id"]}]
            if args[1] == "list"
            else {
                "id": ARGS["build_id"],
                "buildTriggerId": mod.TRIGGER_ID,
                "status": "WORKING",
                "substitutions": {"COMMIT_SHA": ARGS["commit"]},
                "source": {
                    "developerConnectConfig": {
                        "gitRepositoryLink": mod.REPO_LINK,
                        "revision": ARGS["commit"],
                    }
                },
                "sourceProvenance": {
                    "resolvedGitSource": {"url": mod.GIT_URL, "revision": ARGS["commit"]}
                },
            }
        ),
    )
    monkeypatch.setattr(mod, "trusted_main", lambda *_: "b" * 40)
    with pytest.raises(mod.GateError, match="not current main"):
        mod.latest_trigger_build(
            None, ARGS["build_id"], ARGS["commit"], mod.TRIGGER, "", mod.REGION
        )


def test_status_can_merge_primary_traffic_into_tagged_revision():
    doc = service()
    doc["spec"]["traffic"][1]["revisionName"] = "market-info-api-old"
    doc["status"]["traffic"] = [{"revisionName": "market-info-api-old", "percent": 100, "tag": "uat"}]
    assert mod.routes(doc) == mod.routes(doc, status=True)


@pytest.mark.parametrize(
    "additional_tag,newly_serving,should_pass",
    [(False, False, True), (True, False, False), (False, True, False)],
)
def test_known_missing_is_bound_to_exact_tag_and_cannot_serve(
    monkeypatch, tmp_path, additional_tag, newly_serving, should_pass
):
    import json

    doc = service()
    revision = "market-info-api-test"
    known = tmp_path / "missing.json"
    old_ref = f"{mod.HOST}/{mod.SOURCE}/{mod.SOURCE_PACKAGE}@{D}"
    known.write_text(json.dumps({"revisions": {revision: {"image": old_ref, "tags": ["uat"]}}}))
    monkeypatch.setattr(mod, "KNOWN_MISSING", known)
    if additional_tag:
        for table in (doc["spec"], doc["status"]):
            table["traffic"].append({"revisionName": revision, "tag": "another"})
    if newly_serving:
        for table in (doc["spec"], doc["status"]):
            table["traffic"][0]["percent"] = 0
            table["traffic"][1]["percent"] = 100
    protected_ref = f"{mod.HOST}/{mod.RELEASE}/market-info-api@sha256:{'b' * 64}"

    class Read:
        def read(self, url, not_found=False):
            if url.startswith(mod.REVISIONS_URL):
                name = url.split("?", 1)[0].rsplit("/", 1)[-1]
                return {
                    "metadata": {
                        "name": name,
                        "labels": {
                            "serving.knative.dev/service": mod.SERVICE,
                            "serving.knative.dev/serviceUid": "uid",
                        },
                    },
                    "spec": {
                        "containers": [{"image": old_ref if name == revision else protected_ref}]
                    },
                }
            if "/dockerImages/" in url:
                return None if mod.SOURCE in url else {"uri": protected_ref, "tags": []}
            if mod.SOURCE in url:
                return {
                    "name": f"projects/{mod.PROJECT}/locations/{mod.REGION}/repositories/{mod.SOURCE}",
                    "format": "DOCKER",
                    "cleanupPolicyDryRun": True,
                    "cleanupPolicies": {
                        "keep": {
                            "action": "KEEP",
                            "condition": {"tagState": "TAGGED", "tagPrefixes": ["keep-ref-"]},
                        }
                    },
                }
            return {
                "name": f"projects/{mod.PROJECT}/locations/{mod.REGION}/repositories/{mod.RELEASE}",
                "format": "DOCKER",
                "dockerConfig": {"immutableTags": True},
            }

    if should_pass:
        assert mod.protected_previous(Read(), doc)["known_missing_tagged_revisions"] == [revision]
    else:
        with pytest.raises(mod.GateError, match="newly missing"):
            mod.protected_previous(Read(), doc)


def test_retired_zero_traffic_revision_import_is_success(monkeypatch):
    dependencies(monkeypatch)

    class Retired(Fake):
        def request(self, body=None, *, dry_run=False):
            result = super().request(body, dry_run=dry_run)
            if body is not None and not dry_run:
                self.actual["status"]["latestReadyRevisionName"] = "market-info-api-old"
                return deepcopy(self.actual)
            return result

    monkeypatch.setattr(
        mod,
        "_json",
        lambda *_: {
            "metadata": {
                "name": "market-info-api-new",
                "labels": {
                    "commit-sha": ARGS["commit"],
                    "serving.knative.dev/service": mod.SERVICE,
                    "serving.knative.dev/serviceUid": "uid",
                },
            },
            "spec": {"containers": [{"image": IMAGE}]},
            "status": {
                "conditions": [
                    {"type": "Ready", "status": "True", "reason": "Retired"},
                    {"type": "Active", "status": "False"},
                    {"type": "ContainerReady", "status": "True"},
                ]
            },
        },
    )
    result = mod.run(Retired(), mode="apply", **ARGS)
    assert result["outcome"] == "protected_service_revision_imported_retired"
    assert result["revision"] == "market-info-api-new" and result["active_traffic_percent"] == 0


def test_import_waits_for_container_ready(monkeypatch):
    dependencies(monkeypatch)
    details = iter(
        [
            {"type": "ContainerReady", "status": "Unknown"},
            {"type": "ContainerReady", "status": "True"},
        ]
    )
    monkeypatch.setattr(
        mod,
        "_json",
        lambda *_: {
            "metadata": {
                "name": "market-info-api-new",
                "labels": {
                    "commit-sha": ARGS["commit"],
                    "serving.knative.dev/service": mod.SERVICE,
                    "serving.knative.dev/serviceUid": "uid",
                },
            },
            "spec": {"containers": [{"image": IMAGE}]},
            "status": {"conditions": [{"type": "Ready", "status": "True"}, next(details)]},
        },
    )
    monkeypatch.setattr(mod.time, "sleep", lambda _: None)
    result = mod.run(Fake(), mode="apply", **ARGS)
    assert result["outcome"] == "protected_service_revision_ready"


def test_terminal_container_import_failure():
    with pytest.raises(mod.GateError, match="revision import failed"):
        mod.imported_revision(
            {"status": {"conditions": [{"type": "ContainerReady", "status": "False"}]}}
        )


def test_prior_retired_revision_cannot_be_claimed_serving(monkeypatch, tmp_path):
    import json

    doc = service()
    doc["status"]["latestCreatedRevisionName"] = "market-info-api-test"
    for table in (doc["spec"], doc["status"]):
        table["traffic"] = [{"revisionName": "market-info-api-test", "percent": 100}]
    known = tmp_path / "known.json"
    known.write_text(json.dumps({"revisions": {}}))
    monkeypatch.setattr(mod, "KNOWN_MISSING", known)

    class Read:
        def read(self, url, not_found=False):
            if url.startswith(mod.REVISIONS_URL):
                name = url.split("?", 1)[0].rsplit("/", 1)[-1]
                return {
                    "metadata": {
                        "name": name,
                        "labels": {
                            "serving.knative.dev/service": mod.SERVICE,
                            "serving.knative.dev/serviceUid": "uid",
                        },
                    },
                    "spec": {"containers": [{"image": IMAGE}]},
                    "status": {
                        "conditions": [
                            {"type": "Ready", "status": "True", "reason": "Retired"},
                            {"type": "ContainerReady", "status": "True"},
                            {"type": "Active", "status": "False"},
                        ]
                    },
                }
            if "/dockerImages/" in url:
                return {"uri": IMAGE, "tags": []}
            if mod.SOURCE in url:
                return {
                    "name": f"projects/{mod.PROJECT}/locations/{mod.REGION}/repositories/{mod.SOURCE}",
                    "format": "DOCKER",
                    "cleanupPolicyDryRun": True,
                    "cleanupPolicies": {
                        "keep": {
                            "action": "KEEP",
                            "condition": {"tagState": "TAGGED", "tagPrefixes": ["keep-ref-"]},
                        }
                    },
                }
            return {
                "name": f"projects/{mod.PROJECT}/locations/{mod.REGION}/repositories/{mod.RELEASE}",
                "format": "DOCKER",
                "dockerConfig": {"immutableTags": True},
            }

    with pytest.raises(mod.GateError, match="prior latest-created revision import incomplete"):
        mod.protected_previous(Read(), doc)


def test_source_package_and_release_package_are_not_interchangeable(monkeypatch, tmp_path):
    import json
    from urllib.parse import quote

    doc = service()
    known = tmp_path / "missing.json"
    known.write_text(json.dumps({"revisions": {}}))
    monkeypatch.setattr(mod, "KNOWN_MISSING", known)
    source_ref = f"{mod.HOST}/{mod.SOURCE}/{mod.SOURCE_PACKAGE}@{D}"
    release_ref = f"{mod.HOST}/{mod.RELEASE}/{mod.RELEASE_PACKAGE}@{D}"

    class Read:
        wrong_package = False

        def read(self, url, not_found=False):
            if url.startswith(mod.REVISIONS_URL):
                name = url.split("?", 1)[0].rsplit("/", 1)[-1]
                image = source_ref if name.endswith("-old") else release_ref
                if self.wrong_package and name.endswith("-old"):
                    image = f"{mod.HOST}/{mod.SOURCE}/{mod.RELEASE_PACKAGE}@{D}"
                return {"metadata": {"name": name, "labels": {"serving.knative.dev/service": mod.SERVICE, "serving.knative.dev/serviceUid": "uid"}},
                        "spec": {"containers": [{"image": image}]}}
            if "/dockerImages/" in url:
                if f"/{mod.SOURCE}/" in url:
                    assert quote(mod.SOURCE_PACKAGE + "@" + D, safe="") in url
                    return {"uri": source_ref, "tags": ["keep-ref-" + D[7:]]}
                assert quote(mod.RELEASE_PACKAGE + "@" + D, safe="") in url
                return {"uri": release_ref, "tags": []}
            if mod.SOURCE in url:
                return {"name": f"projects/{mod.PROJECT}/locations/{mod.REGION}/repositories/{mod.SOURCE}",
                        "format": "DOCKER", "cleanupPolicyDryRun": True,
                        "cleanupPolicies": {"keep": {"action": "KEEP", "condition": {"tagState": "TAGGED", "tagPrefixes": ["keep-ref-"]}}}}
            return {"name": f"projects/{mod.PROJECT}/locations/{mod.REGION}/repositories/{mod.RELEASE}", "format": "DOCKER", "dockerConfig": {"immutableTags": True}}

    client = Read()
    assert mod.protected_previous(client, doc)["known_missing_tagged_revisions"] == []
    client.wrong_package = True
    with pytest.raises(mod.GateError, match="package mismatch"):
        mod.protected_previous(client, doc)


@pytest.mark.parametrize("changed", ["candidate", "rollback"])
def test_protection_drift_during_dry_run_prevents_apply(monkeypatch, changed):
    dependencies(monkeypatch)
    calls = []
    if changed == "candidate":
        def verify(*args):
            calls.append(args)
            return IMAGE if len(calls) == 1 else IMAGE.replace(D, "sha256:" + "b" * 64)
        monkeypatch.setattr(mod, "verify_build", verify)
    else:
        def protected(*args):
            calls.append(args)
            return {"previous_routes": []} if len(calls) == 1 else {"previous_routes": ["changed"]}
        monkeypatch.setattr(mod, "protected_previous", protected)
    client = Fake()
    with pytest.raises(mod.GateError, match="image protection changed"):
        mod.run(client, mode="apply", **ARGS)
    assert all(body is None or dry for body, dry in client.calls)


def test_concurrent_change_during_revision_readback_blocks_success(monkeypatch):
    dependencies(monkeypatch)
    client = Fake()
    original = mod._json
    def revision(*args):
        client.actual["metadata"]["resourceVersion"] = "concurrent"
        return original(*args)
    monkeypatch.setattr(mod, "_json", revision)
    with pytest.raises(mod.GateError, match="changed during revision readback"):
        mod.run(client, mode="apply", **ARGS)
