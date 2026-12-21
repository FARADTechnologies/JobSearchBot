from __future__ import annotations

import base64
import json
from pathlib import Path

import requests


class StoreConflict(RuntimeError):
    """The document changed underneath us; re-read and retry."""


class JsonStore:
    """A single JSON document with optimistic concurrency.

    read() returns (data, version). write(data, version) only succeeds if the
    document is still at that version, so the bot and the web UI can both edit
    the queue without silently overwriting each other.
    """

    def read(self) -> tuple[list | dict, str | None]:
        raise NotImplementedError

    def write(self, data: list | dict, version: str | None) -> str | None:
        raise NotImplementedError


class LocalJsonStore(JsonStore):
    """File-backed store, used for local runs and tests."""

    def __init__(self, path: str | Path, default: list | dict | None = None) -> None:
        self.path = Path(path)
        self.default = [] if default is None else default

    def read(self) -> tuple[list | dict, str | None]:
        if not self.path.exists():
            return (json.loads(json.dumps(self.default)), None)
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError:
            return (json.loads(json.dumps(self.default)), None)
        try:
            return (json.loads(raw), str(len(raw)))
        except json.JSONDecodeError:
            return (json.loads(json.dumps(self.default)), None)

    def write(self, data: list | dict, version: str | None = None) -> str | None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(data, ensure_ascii=False, indent=2)
        self.path.write_text(raw, encoding="utf-8")
        return str(len(raw))


class GitHubJsonStore(JsonStore):
    """A JSON document in a (private) GitHub repository.

    The application queue holds personal data - drafted letters, the addresses
    they go to, who has been applied to - so it must never live in the public
    code repository. Keeping it in a private repo also gives every change a
    commit of its own, which doubles as the application audit trail.

    The Contents API is natively compare-and-swap: a PUT must carry the blob sha
    it is replacing, and GitHub rejects it with 409 if that is no longer current.
    """

    API = "https://api.github.com"

    def __init__(
        self,
        repo: str,
        path: str,
        token: str,
        branch: str = "main",
        default: list | dict | None = None,
    ) -> None:
        self.repo = repo
        self.path = path
        self.token = token
        self.branch = branch
        self.default = [] if default is None else default

    @property
    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    @property
    def _url(self) -> str:
        return f"{self.API}/repos/{self.repo}/contents/{self.path}"

    def read(self) -> tuple[list | dict, str | None]:
        response = requests.get(
            self._url, headers=self._headers, params={"ref": self.branch}, timeout=30
        )
        if response.status_code == 404:
            return (json.loads(json.dumps(self.default)), None)
        response.raise_for_status()
        payload = response.json()
        raw = base64.b64decode(payload.get("content", "")).decode("utf-8")
        try:
            data = json.loads(raw) if raw.strip() else json.loads(json.dumps(self.default))
        except json.JSONDecodeError:
            data = json.loads(json.dumps(self.default))
        return (data, payload.get("sha"))

    def write(self, data: list | dict, version: str | None = None) -> str | None:
        raw = json.dumps(data, ensure_ascii=False, indent=2)
        body = {
            "message": "Update application queue",
            "content": base64.b64encode(raw.encode("utf-8")).decode("ascii"),
            "branch": self.branch,
        }
        if version:
            body["sha"] = version

        response = requests.put(self._url, headers=self._headers, json=body, timeout=30)
        if response.status_code == 409 or (
            response.status_code == 422 and "sha" in response.text.lower()
        ):
            raise StoreConflict(f"{self.path} changed during write")
        response.raise_for_status()
        return (response.json().get("content") or {}).get("sha")

    def read_binary(self, path: str) -> bytes | None:
        """Fetch a non-JSON file (the CV PDF) from the same repository."""
        response = requests.get(
            f"{self.API}/repos/{self.repo}/contents/{path}",
            headers={**self._headers, "Accept": "application/vnd.github.raw"},
            params={"ref": self.branch},
            timeout=30,
        )
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.content


def mutate(store: JsonStore, change, attempts: int = 5):
    """Apply `change(data)` to the document, retrying if someone else wrote first.

    `change` must be safe to call more than once: on a conflict the document is
    re-read and the function applied again to the fresh copy.
    """
    last_error: Exception | None = None
    for _ in range(attempts):
        data, version = store.read()
        result = change(data)
        try:
            store.write(data, version)
        except StoreConflict as exc:
            last_error = exc
            continue
        return result
    raise RuntimeError(f"Could not write after {attempts} attempts ({last_error})")
