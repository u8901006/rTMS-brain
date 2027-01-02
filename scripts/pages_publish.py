"""Verify committed Pages inputs and wait for an exact artifact to become visible."""

import argparse
import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class VerificationError(RuntimeError):
    """Unsafe or invalid publication; do not deploy."""


class RetryableError(RuntimeError):
    """Temporary failure of the read-only artifact listing."""


def validate_site(docs: Path, source_sha: str, report_date: str, actual_sha: str) -> None:
    if not re.fullmatch(r"[0-9a-f]{40}", source_sha) or actual_sha != source_sha:
        raise VerificationError("Checkout does not match the committed source SHA")
    index = docs / "index.html"
    if not index.is_file() or index.stat().st_size == 0:
        raise VerificationError("Missing or empty docs/index.html")
    if report_date:
        try:
            if datetime.date.fromisoformat(report_date).isoformat() != report_date:
                raise ValueError
        except ValueError as exc:
            raise VerificationError("Expected report date must be YYYY-MM-DD") from exc
        name = f"rtms-{report_date}.html"
        report = docs / name
        if not report.is_file() or report.stat().st_size == 0:
            raise VerificationError(f"Missing or empty committed report: {name}")
        if name not in index.read_text(encoding="utf-8"):
            raise VerificationError(f"Index does not contain the expected report: {name}")


def check_artifact(payload: dict, name: str, artifact_id: int, run_id: int) -> bool:
    """Return False only for a not-yet-visible artifact; reject unsafe results."""
    entries = payload.get("artifacts")
    if not isinstance(entries, list) or any(not isinstance(item, dict) for item in entries):
        raise VerificationError("Unexpected artifact-list response")
    total = payload.get("total_count")
    if not isinstance(total, int) or total != len(entries):
        raise VerificationError("Artifact list is incomplete or malformed")
    matches = [item for item in entries if item.get("name") == name]
    if not matches:
        return False
    if len(matches) != 1:
        raise VerificationError("More than one artifact has the expected name")
    item = matches[0]
    if item.get("id") != artifact_id:
        raise VerificationError("Artifact ID does not match the upload output")
    if item.get("expired") is not False:
        raise VerificationError("Artifact is expired or its expiry status is unknown")
    if not isinstance(item.get("size_in_bytes"), int) or item["size_in_bytes"] <= 0:
        raise VerificationError("Artifact is empty or its size is unknown")
    workflow = item.get("workflow_run")
    if workflow is not None and (
        not isinstance(workflow, dict) or workflow.get("id") != run_id
    ):
        raise VerificationError("Artifact belongs to a different workflow run")
    return True


def wait_visible(fetch, name: str, artifact_id: int, run_id: int, *,
                 attempts: int = 15, interval: int = 10, settle: int = 60,
                 sleep=time.sleep) -> None:
    """Poll the run-scoped REST list and recheck after a settling interval.

    deploy-pages uses a separate artifact backend, so public REST visibility
    alone is not enough to guarantee immediate deploy-side visibility.
    """
    seen = False
    for attempt in range(attempts):
        try:
            ready = check_artifact(fetch(), name, artifact_id, run_id)
        except RetryableError as exc:
            print(f"Artifact list temporarily unavailable: {exc}", flush=True)
            ready = False
        if ready and seen:
            print(f"Verified artifact {artifact_id} ({name}) after settling", flush=True)
            return
        if ready:
            print(f"Artifact {artifact_id} visible; settling for {settle}s", flush=True)
            seen = True
            if attempt + 1 < attempts:
                sleep(settle)
        else:
            seen = False
            print("Waiting for exact artifact visibility", flush=True)
            if attempt + 1 < attempts:
                sleep(interval)
    raise VerificationError("Exact uploaded artifact not verified before the deadline")


def api_get(url: str, token: str) -> dict:
    request = Request(url, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "Cache-Control": "no-cache",
    })
    try:
        with urlopen(request, timeout=15) as response:
            payload = json.load(response)
    except HTTPError as exc:
        if exc.code == 429 or 500 <= exc.code < 600:
            raise RetryableError(f"HTTP {exc.code}") from exc
        raise VerificationError(f"GitHub API rejected verification (HTTP {exc.code})") from exc
    except (URLError, TimeoutError) as exc:
        raise RetryableError("network error") from exc
    except (ValueError, UnicodeError) as exc:
        raise VerificationError("Malformed GitHub API response") from exc
    if not isinstance(payload, dict):
        raise VerificationError("Unexpected GitHub API response")
    return payload


def verify_main(payload: dict, source_sha: str) -> None:
    obj = payload.get("object")
    if (payload.get("ref") != "refs/heads/main"
            or not isinstance(obj, dict) or obj.get("sha") != source_sha):
        raise VerificationError("main advanced or could not be verified; redeploy current main instead")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate")
    validate.add_argument("--docs", type=Path, required=True)
    validate.add_argument("--source-sha", required=True)
    validate.add_argument("--date", default="")
    wait = commands.add_parser("wait")
    wait.add_argument("--name", required=True)
    wait.add_argument("--id", type=int, required=True)
    wait.add_argument("--source-sha", required=True)
    args = parser.parse_args()
    try:
        if args.command == "validate":
            actual_sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
            validate_site(args.docs, args.source_sha, args.date, actual_sha)
            print(f"Validated committed site at {args.source_sha}")
        else:
            run_id = int(os.environ["GITHUB_RUN_ID"])
            repository = os.environ["GITHUB_REPOSITORY"]
            token = os.environ["GH_TOKEN"]
            if not token or not re.fullmatch(r"[\w.-]+/[\w.-]+", repository):
                raise VerificationError("Missing GitHub token or invalid repository")
            if args.id <= 0 or run_id <= 0 or not re.fullmatch(
                rf"github-pages-{run_id}-[1-9][0-9]*", args.name
            ):
                raise VerificationError("Invalid upload output for this workflow run")
            if not re.fullmatch(r"[0-9a-f]{40}", args.source_sha):
                raise VerificationError("Invalid committed source SHA")
            base = f"https://api.github.com/repos/{repository}"
            query = urlencode({"name": args.name, "per_page": 100})
            url = f"{base}/actions/runs/{run_id}/artifacts?{query}"
            wait_visible(lambda: api_get(url, token), args.name, args.id, run_id)
            # Run after settling, under the shared deployment lock. Never deploy
            # an old snapshot over a newer main branch.
            verify_main(api_get(f"{base}/git/ref/heads/main", token), args.source_sha)
    except (VerificationError, RetryableError, KeyError, ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(f"Pages verification failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
