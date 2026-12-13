"""The Palomar submission protocol without a browser, plus registry search.

Implements the agent protocol of https://submit.palomar-registry.org/llms.txt:

1. `POST /api/submit`                      → `pending_secret`, `challenge`
2. tag `palomar-verify-<challenge>` at the commit (proves write access)
3. a *secret* gist containing the challenge (proves who you are)
4. `POST /api/verify`                      → `submission_id`, `access_token`
5. delete the tag and the gist

The access token is a credential: it is stored with mode 0600 and never printed.
Registration (`POST /register`) is never automatic: it needs the digest of a review
that `palomar-kit review` has shown, and an explicit confirmation.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import ssl
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import PALOMAR_DATA_URL, PALOMAR_SUBMIT_URL, __version__
from .util import config_dir, read_json, write_private_json

USER_AGENT = f"palomar-lean-kit/{__version__}"
SETTLED = {"registered", "withdrawn", "verification-failed", "verification-error",
           "review-failed", "dispatch-lost"}
SLOW = {"awaiting-review", "review-ready"}
RELATIONSHIP_LABELS = {
    "maintainer": "maintainer",
    "approved": "approved",
    "I am a responsible author or maintainer": "maintainer",
    "I have approval from a responsible author or maintainer": "approved",
}
CHALLENGE_RE = re.compile(r"^[A-Za-z0-9._-]{8,128}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
PALOMAR_ID_RE = re.compile(r"^PALOMAR-[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{6}$")


class PalomarError(RuntimeError):
    def __init__(self, message: str, status: Optional[int] = None,
                 body: Optional[dict] = None, retry_after: Optional[str] = None):
        super().__init__(message)
        self.status = status
        self.body = body or {}
        self.retry_after = retry_after


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- HTTP

class PalomarClient:
    def __init__(self, submit_url: Optional[str] = None, data_url: Optional[str] = None,
                 timeout: float = 60.0, retries: int = 3, backoff: float = 1.0,
                 sleep: Callable[[float], None] = time.sleep):
        self.submit_url = (submit_url or os.environ.get("PALOMAR_KIT_SUBMIT_URL")
                           or PALOMAR_SUBMIT_URL).rstrip("/")
        self.data_url = (data_url or os.environ.get("PALOMAR_KIT_DATA_URL")
                         or PALOMAR_DATA_URL).rstrip("/")
        self.timeout = timeout
        self.retries = max(0, retries)
        self.backoff = max(0.0, backoff)
        self._sleep = sleep

    def _request(self, method: str, url: str, body: Optional[dict] = None,
                 token: Optional[str] = None) -> Tuple[int, Any]:
        is_get = method.upper() == "GET"
        max_attempts = (1 + self.retries) if is_get else 1
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(max_attempts):
            request = urllib.request.Request(url, data=data, method=method)
            request.add_header("User-Agent", USER_AGENT)
            request.add_header("Accept", "application/json")
            if data is not None:
                request.add_header("Content-Type", "application/json")
            if token:
                request.add_header("Authorization", f"Bearer {token}")
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    raw = response.read().decode("utf-8") or "{}"
                    return response.status, json.loads(raw)
            except urllib.error.HTTPError as exc:
                raw = exc.read().decode("utf-8", errors="replace")
                try:
                    payload = json.loads(raw) if raw else {}
                except json.JSONDecodeError:
                    payload = {"error": raw[:500]}
                message = payload.get("error") or payload.get("message") or exc.reason
                if is_get and 500 <= exc.code < 600 and attempt + 1 < max_attempts:
                    self._sleep(self.backoff * (2 ** attempt))
                    continue
                raise PalomarError(f"HTTP {exc.code}: {message}", exc.code, payload,
                                   exc.headers.get("Retry-After")) from None
            except (urllib.error.URLError, http.client.HTTPException, ssl.SSLError,
                    TimeoutError, ConnectionResetError, OSError) as exc:
                if attempt + 1 < max_attempts:
                    self._sleep(self.backoff * (2 ** attempt))
                    continue
                detail = exc.reason if isinstance(exc, urllib.error.URLError) else exc
                raise PalomarError(f"cannot reach {url}: {detail}") from None

    # -- submission service
    def intake(self, repository: str, commit: str, comparator_config_path: str,
               relationship: str, project_path: Optional[str] = None,
               metadata_path: Optional[str] = None, existing_id: Optional[str] = None) -> dict:
        body: Dict[str, Any] = {"repository": repository, "commit": commit,
                                "comparator_config_path": comparator_config_path,
                                "authorization_relationship": relationship}
        if project_path:
            body["project_path"] = project_path
        if metadata_path:
            body["formalization_metadata_path"] = metadata_path
        if existing_id:
            body["existing_id"] = existing_id
        return self._request("POST", f"{self.submit_url}/api/submit", body)[1]

    def verify(self, pending_secret: str, gist_id: str) -> dict:
        return self._request("POST", f"{self.submit_url}/api/verify",
                             {"pending_secret": pending_secret, "gist_id": gist_id})[1]

    def submission(self, token: str) -> dict:
        return self._request("GET", f"{self.submit_url}/api/submission", token=token)[1]

    def review(self, token: str) -> Optional[dict]:
        try:
            return self._request("GET", f"{self.submit_url}/api/review", token=token)[1]
        except PalomarError as exc:
            if exc.status == 404:
                return None
            raise

    def register(self, token: str, review_sha256: str) -> dict:
        return self._request("POST", f"{self.submit_url}/register",
                             {"review_sha256": review_sha256}, token=token)[1]

    def withdraw(self, token: str) -> dict:
        return self._request("POST", f"{self.submit_url}/withdraw", {}, token=token)[1]

    # -- public data API (read-only)
    def search(self, query: str = "", **params: str) -> dict:
        args = {k: v for k, v in params.items() if v}
        if query:
            args["q"] = query
        url = f"{self.data_url}/api/v1/results"
        if args:
            url += "?" + urllib.parse.urlencode(args)
        return self._request("GET", url)[1]


# --------------------------------------------------------------------------- gh

class GhError(RuntimeError):
    pass


class Gh:
    """Thin wrapper over the GitHub CLI; every call is an argument vector, never a shell."""

    def __init__(self, exe: Optional[str] = None):
        self.exe = exe or os.environ.get("PALOMAR_KIT_GH") or "gh"

    def call(self, args: List[str], input: Optional[str] = None, check: bool = True) -> str:
        try:
            proc = subprocess.run([self.exe] + args, input=input, capture_output=True, text=True,
                                  stdin=None if input is not None else subprocess.DEVNULL)
        except FileNotFoundError:
            raise GhError("the GitHub CLI `gh` is not installed") from None
        if check and proc.returncode != 0:
            raise GhError(f"gh {' '.join(args[:3])}… failed: {proc.stderr.strip()[:300]}")
        return proc.stdout

    def authenticated(self) -> bool:
        try:
            self.call(["auth", "status"])
            return True
        except GhError:
            return False

    def scopes(self) -> List[str]:
        out = self.call(["api", "-i", "user"], check=False)
        for line in out.splitlines():
            if line.lower().startswith("x-oauth-scopes:"):
                return [s.strip() for s in line.split(":", 1)[1].split(",") if s.strip()]
        return []

    def commit_exists(self, repo: str, sha: str) -> bool:
        try:
            out = self.call(["api", f"repos/{repo}/commits/{sha}", "--jq", ".sha"])
            return out.strip() == sha
        except GhError:
            return False

    def workflow_runs(self, repo: str, sha: str) -> List[dict]:
        out = self.call(["run", "list", "--repo", repo, "--commit", sha, "--limit", "50",
                         "--json", "workflowName,status,conclusion,url"], check=False)
        try:
            return json.loads(out or "[]")
        except json.JSONDecodeError:
            return []

    def create_tag(self, repo: str, challenge: str, sha: str) -> None:
        self.call(["api", "-X", "POST", f"repos/{repo}/git/refs",
                   "-f", f"ref=refs/tags/palomar-verify-{challenge}", "-f", f"sha={sha}"])

    def delete_tag(self, repo: str, challenge: str) -> None:
        self.call(["api", "-X", "DELETE", f"repos/{repo}/git/refs/tags/palomar-verify-{challenge}"])

    def create_secret_gist(self, content: str) -> str:
        payload = json.dumps({"public": False, "files": {"palomar.txt": {"content": content}}})
        out = self.call(["api", "-X", "POST", "gists", "--input", "-"], input=payload)
        try:
            gist = json.loads(out)
        except json.JSONDecodeError:
            raise GhError("could not read the gist id returned by GitHub") from None
        if gist.get("public") is not False:
            raise GhError("GitHub did not create a secret gist")
        return str(gist["id"])

    def delete_gist(self, gist_id: str) -> None:
        self.call(["api", "-X", "DELETE", f"gists/{gist_id}"])


# --------------------------------------------------------------------------- token store

class Store:
    """Submission records (including the bearer token) under ~/.config/palomar-kit, mode 0600."""

    def __init__(self, root: Optional[Path] = None):
        self.root = (root or config_dir()) / "submissions"

    def path(self, submission_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", submission_id):
            raise ValueError(f"invalid submission id {submission_id!r}")
        return self.root / f"{submission_id}.json"

    def save(self, record: dict) -> Path:
        path = self.path(record["submission_id"])
        write_private_json(path, record)
        write_private_json(self.root / "latest.json", {"submission_id": record["submission_id"]})
        return path

    def load(self, submission_id: Optional[str] = None) -> dict:
        if submission_id is None:
            latest = self.root / "latest.json"
            if not latest.is_file():
                raise FileNotFoundError("no saved submission (run `palomar-kit submit` first)")
            submission_id = read_json(latest)["submission_id"]
        path = self.path(submission_id)
        if not path.is_file():
            raise FileNotFoundError(f"no saved submission {submission_id}")
        mode = path.stat().st_mode & 0o777
        if mode & 0o077:
            os.chmod(path, 0o600)
        return read_json(path)

    def update(self, submission_id: str, **fields: Any) -> dict:
        record = self.load(submission_id)
        record.update(fields)
        self.save(record)
        return record

    def all(self) -> List[dict]:
        if not self.root.is_dir():
            return []
        records = []
        for path in sorted(self.root.glob("*.json")):
            if path.name != "latest.json":
                try:
                    records.append(read_json(path))
                except (OSError, ValueError):
                    pass
        return records


def redact(record: dict) -> dict:
    return {k: ("***" if k in ("access_token", "pending_secret") else v) for k, v in record.items()}


# --------------------------------------------------------------------------- flows

@dataclass
class SubmitRequest:
    repository: str
    commit: str
    comparator_config_path: str = "comparator.json"
    relationship: str = "maintainer"
    project_path: Optional[str] = None
    metadata_path: Optional[str] = None
    existing_id: Optional[str] = None

    def validate(self) -> None:
        if not REPO_RE.match(self.repository):
            raise ValueError("repository must look like owner/name")
        if not SHA_RE.match(self.commit):
            raise ValueError("commit must be a full 40-character lowercase SHA")
        if self.relationship not in RELATIONSHIP_LABELS:
            raise ValueError("relationship must be `maintainer` or `approved`")
        if self.existing_id and not PALOMAR_ID_RE.match(self.existing_id):
            raise ValueError("existing id must look like PALOMAR-YYYY-MM-DD-NNNNNN")
        for value in (self.comparator_config_path, self.project_path, self.metadata_path):
            if value and (value.startswith("/") or ".." in Path(value).parts):
                raise ValueError(f"paths must be repository-relative: {value}")

    @property
    def label(self) -> str:
        return RELATIONSHIP_LABELS[self.relationship]


def preflight_status(gh: Gh, repo: str, sha: str) -> Tuple[Optional[str], Optional[str]]:
    """Conclusion and URL of the Palomar preflight workflow run for `sha`, if any."""
    for run_info in gh.workflow_runs(repo, sha):
        if "preflight" in (run_info.get("workflowName") or "").lower():
            return run_info.get("conclusion") or run_info.get("status"), run_info.get("url")
    return None, None


def submit(request: SubmitRequest, client: PalomarClient, gh: Gh, store: Store,
           log=print) -> dict:
    """Run the five-step protocol; the tag and gist are removed even when a step fails."""
    request.validate()
    log("1/5 POST /api/submit")
    intake = client.intake(request.repository, request.commit, request.comparator_config_path,
                           request.label, request.project_path, request.metadata_path,
                           request.existing_id)
    pending, challenge = intake.get("pending_secret"), intake.get("challenge")
    if not pending or not challenge:
        raise PalomarError("the intake response has no pending_secret/challenge", body=redact(intake))
    if not CHALLENGE_RE.match(challenge):
        raise PalomarError("refusing an unexpected challenge string (unsafe as a tag name)")
    gist_id: Optional[str] = None
    tag_created = False
    result: Optional[dict] = None
    try:
        log(f"2/5 tag palomar-verify-{challenge[:6]}… at {request.commit[:12]}")
        gh.create_tag(request.repository, challenge, request.commit)
        tag_created = True
        log("3/5 secret gist with the challenge")
        gist_id = gh.create_secret_gist(challenge)
        log("4/5 POST /api/verify")
        result = client.verify(pending, gist_id)
    finally:
        log("5/5 cleanup: delete the temporary tag and gist")
        cleanup_errors = []
        if tag_created:
            try:
                gh.delete_tag(request.repository, challenge)
            except GhError as exc:
                cleanup_errors.append(str(exc))
        if gist_id:
            try:
                gh.delete_gist(gist_id)
            except GhError as exc:
                cleanup_errors.append(str(exc))
        for message in cleanup_errors:
            log(f"   cleanup problem (delete it by hand): {message}")
    submission_id, token = result.get("submission_id"), result.get("access_token")
    if not submission_id or not token:
        raise PalomarError("the verify response has no submission_id/access_token", body=redact(result))
    record = {"submission_id": submission_id, "access_token": token,
              "repository": request.repository, "commit": request.commit,
              "comparator_config_path": request.comparator_config_path,
              "authorization_relationship": request.label, "created_at": now()}
    store.save(record)
    return record


def poll_interval(status: Optional[str]) -> int:
    """Human-pace polling as the protocol asks: 60 s while running, 300 s while waiting on review."""
    return 300 if status in SLOW else 60


def summarize_submission(payload: dict) -> List[str]:
    lines = [f"status: {payload.get('status')}"]
    run_info = payload.get("run") or {}
    if isinstance(run_info, dict) and run_info.get("url"):
        lines.append(f"verification run: {run_info['url']}")
    for key in ("registered_url", "estimate", "review_service_issue"):
        if payload.get(key):
            lines.append(f"{key}: {payload[key]}")
    events = payload.get("events") or []
    for event in events[-5:]:
        if isinstance(event, dict):
            lines.append(f"  · {event.get('at') or event.get('time') or ''} "
                         f"{event.get('status') or event.get('type') or ''} {event.get('message') or ''}".rstrip())
    return lines


def record_review(store: Store, submission_id: str, review: dict) -> Optional[str]:
    digest = review.get("review_sha256")
    if digest:
        store.update(submission_id, review_shown={"sha256": digest, "at": now()})
    return digest


def check_register_allowed(record: dict, review_sha256: str) -> None:
    shown = record.get("review_shown") or {}
    if shown.get("sha256") != review_sha256:
        raise PermissionError("register only a review you have read: run `palomar-kit review` "
                              "and pass the review_sha256 it printed")
