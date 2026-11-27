"""GitHub access, live and mock.

Live mode uses the GitHub REST API over urllib (stdlib). It only ever
READS the PR (diff, files, checks) unless a review is posted — and posting
is itself gated by the safety confirmation gate in safety.py.

Mock mode reads a fixture directory instead of the network, so a judge can
run the whole agent with no credentials at all:

    fixtures/<name>/pr.json     PR metadata (number, title, author, base/head)
    fixtures/<name>/diff.patch  unified diff of the PR
    fixtures/<name>/repo/       snapshot of the PR branch, with tests

No real people are ever contacted in mock mode.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass


@dataclass
class PullRequest:
    number: int
    title: str
    author: str
    base_ref: str
    head_ref: str
    diff_text: str
    files: list  # [{path, status}]


class GitHubError(Exception):
    pass


class LiveGitHubClient:
    def __init__(self, token: str, repo: str, api_base: str = "https://api.github.com") -> None:
        self.token = token
        self.repo = repo
        self.api_base = api_base.rstrip("/")

    def _request(self, method: str, path: str, body: dict | None = None) -> dict | list | str:
        url = f"{self.api_base}/repos/{self.repo}{path}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        if data:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read().decode("utf-8", "replace")
                ctype = resp.headers.get("Content-Type", "")
                return json.loads(raw) if "json" in ctype else raw
        except urllib.error.HTTPError as exc:
            raise GitHubError(f"GitHub API {method} {path} -> HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:300]}") from exc

    def get_pull_request(self, number: int) -> PullRequest:
        meta = self._request("GET", f"/pulls/{number}")
        # Fetch the diff with the diff media type.
        url = f"{self.api_base}/repos/{self.repo}/pulls/{number}"
        req = urllib.request.Request(url, method="GET")
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/vnd.github.diff")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                diff_text = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raise GitHubError(f"GitHub diff fetch -> HTTP {exc.code}") from exc
        files = self._request("GET", f"/pulls/{number}/files")
        return PullRequest(
            number=number,
            title=meta.get("title", ""),
            author=(meta.get("user") or {}).get("login", ""),
            base_ref=(meta.get("base") or {}).get("ref", ""),
            head_ref=(meta.get("head") or {}).get("ref", ""),
            diff_text=diff_text,
            files=[{"path": f.get("filename", ""), "status": f.get("status", "")} for f in files],
        )

    def post_review_comments(self, number: int, comments: list[dict]) -> dict:
        """Post a pull-request review with inline comments. Gated upstream."""
        body = {
            "event": "COMMENT",
            "body": "PR Gatekeeper review — see inline comments.",
            "comments": comments,
        }
        return self._request("POST", f"/pulls/{number}/reviews", body)

    def post_issue_comment(self, number: int, body_text: str) -> dict:
        return self._request("POST", f"/issues/{number}/comments", {"body": body_text})


class MockGitHubClient:
    """Reads a fixture directory. No network, no credentials, no real people."""

    def __init__(self, fixture_dir: str) -> None:
        self.fixture_dir = fixture_dir

    def get_pull_request(self, number: int | None = None) -> PullRequest:
        with open(os.path.join(self.fixture_dir, "pr.json"), encoding="utf-8") as fh:
            meta = json.load(fh)
        with open(os.path.join(self.fixture_dir, "diff.patch"), encoding="utf-8") as fh:
            diff_text = fh.read()
        return PullRequest(
            number=meta.get("number", 1),
            title=meta.get("title", ""),
            author=meta.get("author", ""),
            base_ref=meta.get("base_ref", "main"),
            head_ref=meta.get("head_ref", "pr-branch"),
            diff_text=diff_text,
            files=meta.get("files", []),
        )

    def post_review_comments(self, number: int, comments: list[dict]) -> dict:
        """Mock post: record what WOULD be posted, return a fake receipt."""
        return {
            "mock": True,
            "posted_review_comments": len(comments),
            "note": "Mock mode: nothing was sent to GitHub.",
        }

    def post_issue_comment(self, number: int, body_text: str) -> dict:
        return {"mock": True, "posted_issue_comment": True, "chars": len(body_text)}
