"""Emit only bounded process-version evidence for an explicit health probe."""
from __future__ import annotations

import json
import os
import platform
import pyexpat
import re
import ssl
import uuid
from datetime import datetime, timezone


def emit_runtime_measurement() -> None:
    try:
        _emit_runtime_measurement()
    except (OSError, ValueError, IndexError, TypeError, AttributeError):
        # A diagnostic request must never change the public health response.
        return


def _emit_runtime_measurement() -> None:
    commit = os.environ.get("APP_SOURCE_COMMIT", "")
    revision = os.environ.get("K_REVISION", "")
    if (os.environ.get("K_SERVICE") != "market-info-api"
        or not re.fullmatch(r"[0-9a-f]{40}", commit)
        or not re.fullmatch(r"market-info-api-[a-z0-9-]{1,80}", revision)):
        return
    versions = {
        "python": platform.python_version(),
        "openssl": ssl.OPENSSL_VERSION.split()[1],
        "libexpat": pyexpat.EXPAT_VERSION.removeprefix("expat_"),
    }
    if not all(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", v) for v in versions.values()):
        return
    measured = datetime.now(timezone.utc).isoformat()
    measurement_id = uuid.uuid4().hex
    try:
        for runtime, version in versions.items():
            print(json.dumps({
                "event": "software_factory.runtime_version", "schema_version": 1,
                "service": "market-info-api", "provider": "cloud-run", "phase": "runtime",
                "runtime": runtime, "version": version, "observed_at": measured,
                "deployment_id": revision, "commit_sha": commit, "measurement_id": measurement_id,
            }), flush=True)
    except OSError:
        # Observation failure must not change the public health contract.
        return
