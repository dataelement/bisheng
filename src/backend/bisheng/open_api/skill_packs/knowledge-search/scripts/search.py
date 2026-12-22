#!/usr/bin/env python3
"""Search and manage knowledge-space files with a configured personal token.

Credential lookup order for every call:

1. the environment variable ``KNOWLEDGE_API_KEY`` (explicit per-process override);
2. this skill's own credentials file, profile keyed by the platform Base URL.
   ``--configure`` writes it once; it is readable only by the current user and
   survives new agent sessions, which do not inherit shell profile files.

The script runs on any Python 3.8+ with the standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import uuid
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen

# Rendered with the instance address when the pack is downloaded from the
# platform; left as a placeholder when the script runs from the source tree.
DEFAULT_BASE_URL = "{{BASE_URL}}"
ENV_KEY = "KNOWLEDGE_API_KEY"
APP_DIR_NAME = "knowledge-search"
CREDENTIALS_FILE = "credentials.json"
REQUEST_TIMEOUT_SECONDS = 60
LIST_TYPES = {"space": 3, "doc": 0}
_PLACEHOLDER_KEYS = {"<key>", "<api-key>", "<api_key>", "{{key}}", "$" + ENV_KEY, "${" + ENV_KEY + "}"}


class CredentialError(Exception):
    """A credentials problem the agent must act on; the message says how."""


# ── configuration helpers ────────────────────────────────────────────────────


def _default_base_url() -> str:
    # The renderer blindly replaces the placeholder everywhere in this file, so
    # the "still a placeholder?" test must not spell it out a second time.
    return "" if DEFAULT_BASE_URL.startswith("{{") else DEFAULT_BASE_URL


def _saved_default_base_url() -> str:
    """Platform address the user saved with --configure: the origin their browser uses.

    Preferred over the baked address, which the server can only infer from proxy
    headers. Never read from retrieved content; only --configure writes it.
    """
    try:
        store = _read_store(_credentials_path())
    except CredentialError:
        return ""  # key resolution reports the corrupt file with its path
    value = str(store.get("default_base_url") or "")
    try:
        return _normalize_base_url(value) if value else ""
    except ValueError:
        return ""


def _normalize_base_url(raw: str) -> str:
    parts = urlsplit((raw or "").strip())
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        raise ValueError("--base-url must be an absolute HTTP(S) URL")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/"), "", ""))


def _credentials_path() -> str:
    if os.name == "nt":
        root = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME", "")
        root = xdg if os.path.isabs(xdg) else os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(root, APP_DIR_NAME, CREDENTIALS_FILE)


def _mask(key: str) -> str:
    head = key[:7] if key.startswith("bs-") and key.count("-") >= 2 else ""
    return f"{head}********{key[-4:]}"


def _read_store(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as handle:
            store = json.load(handle)
    except FileNotFoundError:
        return {"version": 1, "profiles": {}}
    except (OSError, ValueError) as exc:
        raise CredentialError(
            f"credentials file {path} is unreadable or not valid JSON ({exc}). "
            "Fix or delete it, then run --configure again."
        )
    if not isinstance(store, dict) or not isinstance(store.get("profiles"), dict):
        raise CredentialError(
            f"credentials file {path} has an unexpected layout. Delete it, then run --configure again."
        )
    return store


def _write_store(path: str, store: dict) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    if os.name != "nt":
        os.chmod(directory, 0o700)
    # mkstemp gives an O_EXCL 0600 file in the same directory; os.replace then
    # swaps it in atomically and replaces (never follows) a planted symlink.
    fd, temp_path = tempfile.mkstemp(prefix=".credentials-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(store, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        for attempt in range(3):
            try:
                os.replace(temp_path, path)
                break
            except PermissionError:  # antivirus / indexer holding the file on Windows
                if attempt == 2:
                    raise
                time.sleep(0.2)
        if os.name != "nt":
            os.chmod(path, 0o600)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def _resolve_key(base_url: str) -> tuple[str, str]:
    """Return (key, human-readable source). Raises CredentialError with the fix."""
    env_key = os.environ.get(ENV_KEY, "").strip()
    if env_key:
        return env_key, f"environment variable {ENV_KEY}"
    path = _credentials_path()
    store = _read_store(path)
    profile = store["profiles"].get(base_url) or {}
    key = str(profile.get("api_key") or "").strip()
    if key:
        return key, f"credentials file {path}"
    lines = [
        f"No API key for {base_url}.",
        "Save the user's personal access token once (it then works in every new session):",
        "  python3 scripts/search.py --configure --base-url <platform address> --api-key <key>",
        "The platform address is the one the user opens in the browser; the setup command",
        "copied from the platform's AI assistant access page already contains both values.",
        f"It is stored in {path}, readable only by the current user.",
        f"Alternatively set {ENV_KEY} for this process only.",
    ]
    others = sorted(name for name in store["profiles"] if name != base_url)
    if others:
        lines.append("Other platforms already saved in that file: " + ", ".join(others))
        lines.append("Pass --base-url <one of them> if the user means that platform.")
    raise CredentialError("\n".join(lines))


# ── HTTP ─────────────────────────────────────────────────────────────────────


def _call(
    url: str, token: str, body: bytes | Iterable[bytes] | None = None, *,
    source: str = "", content_type: str = "application/json", content_length: int | None = None,
    output=print, handle_tag_errors=False,
) -> int:
    headers = {"Content-Type": content_type}
    if content_length is not None:
        headers["Content-Length"] = str(content_length)
    request = Request(url, data=body, method="POST" if body is not None else "GET", headers=headers)
    request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            output(response.read().decode("utf-8"))
    except HTTPError as exc:
        # Surface the API's business error body: its status_code (e.g. 26044
        # data-scope restricted, 26040 capability off) tells the agent which
        # action to take — see references/api.md.
        detail = exc.read().decode("utf-8", "replace")
        if handle_tag_errors and exc.code in (400, 409, 422):
            try:
                error = json.loads(detail)
            except ValueError:
                error = None
            if isinstance(error, dict) and error.get("status_code") in (18074, 18077):
                output(detail)
                return 0
        print(f"knowledge search failed: HTTP {exc.code}", file=sys.stderr)
        if detail:
            print(detail, file=sys.stderr)
        if exc.code == 401 and source:
            print(_unauthorized_hint(source), file=sys.stderr)
        return 1
    except (URLError, OSError) as exc:
        # No HTTP status came back at all: the address itself is unreachable from
        # this machine, which credentials cannot fix.
        print(f"knowledge search failed: {exc}", file=sys.stderr)
        print(
            "The platform address could not be reached from this machine. This skill only works "
            "where that address opens — an AI assistant installed on the user's own computer, not "
            "one running on a vendor's servers. Tell the user; do not retry or look for another way.",
            file=sys.stderr,
        )
        return 1
    return 0


def _unauthorized_hint(source: str) -> str:
    if source.startswith("environment variable"):
        return (
            f"The rejected key came from the {source}, which takes precedence over the "
            f"credentials file. Unset {ENV_KEY} if it is stale, or ask the user for a fresh key."
        )
    return (
        f"The rejected key came from the {source}. Ask the user to generate a fresh key on the "
        "platform and run: python3 scripts/search.py --configure --api-key <key>"
    )


# ── --configure ──────────────────────────────────────────────────────────────


def _key_for_configure(explicit: str | None) -> str:
    candidate, origin = "", ""
    if explicit is not None:
        candidate, origin = explicit.strip(), "--api-key"
    else:
        try:
            piped = sys.stdin is not None and not sys.stdin.isatty()
        except ValueError:  # stdin closed
            piped = False
        if piped:
            candidate, origin = (sys.stdin.readline() or "").strip(), "stdin"
        if not candidate:
            candidate, origin = os.environ.get(ENV_KEY, "").strip(), f"environment variable {ENV_KEY}"
    if not candidate:
        raise CredentialError(
            "No key given. Run: python3 scripts/search.py --configure --api-key <key> (or pipe the key on stdin)."
        )
    if candidate in _PLACEHOLDER_KEYS or any(ch.isspace() for ch in candidate) or len(candidate) < 8:
        raise CredentialError(
            f"The value from {origin} does not look like a real key (a placeholder, whitespace "
            "or too short). Paste the key exactly as shown on the platform."
        )
    return candidate


def _verify_key(base_url: str, key: str) -> tuple[str, str, str]:
    """Probe the list endpoint. Returns (decision, reason, response body).

    decision: "ok" (save), "unverified" (save, warn) or "reject" (do not save).
    A once-only key must not be lost to a transient outage, so only proof that
    the key or the address is wrong blocks saving.
    """
    request = Request(
        f"{base_url}/api/v2/filelib/?page_size=1",
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            raw = response.read().decode("utf-8", "replace")
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        if exc.code == 401:
            return (
                "reject",
                "the platform rejected this key (HTTP 401): malformed, revoked, expired or holder disabled",
                detail,
            )
        if exc.code in (404, 405):
            return (
                "reject",
                f"{base_url} has no knowledge API at this address (HTTP {exc.code}); check --base-url",
                detail,
            )
        if exc.code == 403:
            return "ok", "the key is valid; the platform answered with a business restriction (see body)", detail
        return "unverified", f"HTTP {exc.code}", detail
    except (URLError, OSError) as exc:
        return "unverified", str(exc), ""
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = None
    if not isinstance(parsed, dict) or "status_code" not in parsed:
        return "reject", f"{base_url} answered, but not with this platform's API (a web page?); check --base-url", ""
    return "ok", "verified", raw


def _configure(base_url: str, explicit_key: str | None) -> int:
    key = _key_for_configure(explicit_key)
    path = _credentials_path()
    store = _read_store(path)  # a corrupt file is refused here, never overwritten
    decision, reason, body = _verify_key(base_url, key)
    if decision == "reject":
        print(f"Key not saved: {reason}", file=sys.stderr)
        if body:
            print(body, file=sys.stderr)
        return 1
    store["profiles"][base_url] = {
        "base_url": base_url,
        "api_key": key,
        "key_mask": _mask(key),
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),  # noqa: UP017 - datetime.UTC needs 3.11
    }
    store["default_base_url"] = base_url
    _write_store(path, store)
    print(f"Saved API key {_mask(key)} for {base_url} to {path}")
    print(f"Later calls use {base_url} by default; pass --base-url only for another platform.")
    if decision == "unverified":
        print(
            f"Warning: saved but not verified ({reason}). Run: python3 scripts/search.py --list-knowledge-bases space",
            file=sys.stderr,
        )
    else:
        print(reason)
        if body and decision == "ok" and reason != "verified":
            print(body)
    env_key = os.environ.get(ENV_KEY, "").strip()
    if env_key and env_key != key:
        print(
            f"Warning: {ENV_KEY} is set in this process ({_mask(env_key)}) and takes precedence "
            "over the saved key; unset it if it is stale.",
            file=sys.stderr,
        )
    return 0


# ── entry point ──────────────────────────────────────────────────────────────


def _plan_folder(root: Path) -> dict:
    """List source-relative paths, including the selected root, without following links."""
    if root.is_symlink() or getattr(root, "is_junction", lambda: False)() or not root.is_dir():
        raise ValueError("Select a local directory, not a link or file.")
    root = root.resolve(strict=True)
    if not root.name:
        raise ValueError("Select a named folder.")
    folders, files, skipped = [], [], []
    pending = [root]
    while pending:
        folder = pending.pop()
        relative = folder.relative_to(root.parent)
        folders.append(relative.as_posix())
        children = []
        for entry in sorted(folder.iterdir(), key=lambda item: item.name):
            path = (relative / entry.name).as_posix()
            if entry.is_symlink() or getattr(entry, "is_junction", lambda: False)():
                skipped.append({"path": path, "reason": "link"})
            elif entry.is_dir():
                children.append(entry)
            elif not entry.is_file():
                skipped.append({"path": path, "reason": "special_file"})
            elif not entry.stat().st_size:
                skipped.append({"path": path, "reason": "empty_file"})
            else:
                files.append(path)
        pending.extend(reversed(children))
    return {"folders": folders, "files": files, "skipped": skipped}


def _multipart_file(path: Path, parent_id: int | None):
    boundary = uuid.uuid4().hex
    filename = path.name.replace('"', "%22")
    if any(ord(char) < 32 or char == "\\" for char in filename):
        raise ValueError("The file name contains an unsupported character.")
    prefix = b""
    if parent_id is not None:
        prefix = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="parent_id"\r\n\r\n{parent_id}\r\n'
        ).encode()
    prefix += (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        'Content-Type: application/octet-stream\r\n\r\n'
    ).encode()
    suffix = f"\r\n--{boundary}--\r\n".encode()

    def chunks():
        with path.open("rb") as stream:
            yield prefix
            while chunk := stream.read(65536):
                yield chunk
            yield suffix

    return chunks(), f"multipart/form-data; boundary={boundary}", len(prefix) + path.stat().st_size + len(suffix)


def _append_upload_tags(root, token, source, space_id, file_id, tag_ids, only_if_untagged=False):
    def request(path, payload=None):
        raw = []
        body = json.dumps(payload).encode() if payload is not None else None
        if _call(f"{root}/{path}", token, body, source=source, output=raw.append,
                 handle_tag_errors=payload is not None):
            raise ValueError("Tag request failed")
        result = json.loads(raw[0])
        if result["status_code"] != 200 and not (payload and result["status_code"] in (18074, 18077)):
            raise ValueError(f"Tag request rejected ({result['status_code']})")
        return result

    for attempt in range(2):
        rows = request(f"file/list?knowledge_id={space_id}&file_ids={file_id}")["data"]["data"]
        if len(rows) != 1 or rows[0]["id"] != file_id or rows[0]["knowledge_id"] != space_id:
            raise ValueError("Uploaded file is unavailable")
        row = rows[0]
        if row["status"] != 2:
            state = "processing" if row["status"] in (1, 4, 5) else "not_parsed"
            return {"state": state, "status": row["status"]}

        current = [tag["id"] for tag in row["tags"]]
        final = list(dict.fromkeys(current + tag_ids))
        if final == current or (only_if_untagged and current):
            return {"state": "unchanged", "tag_ids": current}
        if len(final) > 10:
            return {"state": "over_limit", "tag_ids": current, "excess": len(final) - 10}
        response = request("file/tags", {
            "knowledge_id": space_id, "file_id": file_id, "tag_ids": final, "expected_tag_ids": current,
        })
        if response["status_code"] == 18074:
            return {"state": "processing"}
        if response["status_code"] == 18077:
            if attempt:
                return {"state": "conflict"}
            continue
        saved = response["data"]
        if saved["file_id"] != file_id or set(saved["tag_ids"]) != set(final):
            raise ValueError("Could not verify saved tags")
        return {"state": "saved", "tag_ids": final}


def _space_operation(args: argparse.Namespace, base: str, token: str, source: str) -> int:
    if args.space_id is None or args.space_id <= 0:
        raise ValueError("--space-id must be a positive knowledge space ID.")
    if args.parent_id is not None and args.parent_id <= 0:
        raise ValueError("--parent-id must be a positive folder ID.")
    root = f"{base}/api/v2/filelib"
    if args.find_files:
        params = {"knowledge_id": args.space_id, "keyword": args.find_files, "page_size": 100}
        if args.cursor:
            params["cursor"] = args.cursor
        return _call(f"{root}/file/list?{urlencode(params)}", token, source=source)
    if args.list_folders or args.file_status:
        params = [("knowledge_id", args.space_id), ("page_size", 100)]
        if args.parent_id is not None:
            params.append(("parent_id", args.parent_id))
        if args.cursor:
            params.append(("cursor", args.cursor))
        if args.list_folders:
            params.extend([("file_type", 0), ("include_descendants", "true")])
        else:
            params.extend(("file_ids", file_id) for file_id in args.file_status)
        return _call(f"{root}/file/list?{urlencode(params)}", token, source=source)
    if args.list_tags:
        return _call(f"{root}/tag/{args.space_id}", token, source=source)
    if args.list_recycle_bin:
        params = {"knowledge_id": args.space_id, "page_size": 100}
        if args.name:
            params["keyword"] = args.name
        if args.cursor:
            params["cursor"] = args.cursor
        return _call(f"{root}/recycle_bin?{urlencode(params)}", token, source=source)

    if not args.confirmed:
        raise ValueError("Show the operation and its target to the user first. Pass --confirmed after their approval.")
    if args.apply_upload_tags is not None:
        tag_ids = list(dict.fromkeys(args.tag_id or []))
        if args.apply_upload_tags <= 0 or not 1 <= len(tag_ids) <= 10 or min(tag_ids) <= 0:
            raise ValueError("Supply a positive file ID and one to ten positive tag IDs.")
        try:
            result = _append_upload_tags(
                root, token, source, args.space_id, args.apply_upload_tags, tag_ids, args.only_if_untagged,
            )
        except (KeyError, TypeError) as exc:
            raise ValueError("Unexpected file or tag response. Check the current tags before retrying.") from exc
        print(json.dumps(result))
        return 0
    if args.replace_upload or args.cancel_upload:
        fields = {"confirmation_token": args.replace_upload or args.cancel_upload,
                  "decision": "replace" if args.replace_upload else "cancel"}
        if args.parent_id is not None:
            fields["parent_id"] = args.parent_id
        return _call(f"{root}/file/{args.space_id}", token, urlencode(fields).encode(), source=source,
                     content_type="application/x-www-form-urlencoded")
    if args.upload is not None:
        body, content_type, length = _multipart_file(Path(args.upload), args.parent_id)
        return _call(
            f"{root}/file/{args.space_id}", token, body, source=source,
            content_type=content_type, content_length=length,
        )
    if args.create_folder is not None:
        endpoint = f"folder/{args.space_id}"
        payload = {"name": args.create_folder, "parent_id": args.parent_id}
    elif args.create_tag is not None:
        endpoint = f"tag/{args.space_id}"
        payload = {"tag_name": args.create_tag}
    elif args.trash or args.restore:
        ids = args.trash or args.restore
        if len(ids) > 50 or any(resource_id <= 0 for resource_id in ids):
            raise ValueError("Select between 1 and 50 positive resource IDs.")
        endpoint = "recycle_bin/trash" if args.trash else "recycle_bin/restore"
        payload = {"knowledge_id": args.space_id, "ids": ids}
    else:
        endpoint = "file/tags"
        payload = {"knowledge_id": args.space_id, "file_id": args.set_tags, "tag_ids": args.tag_id or []}
        if args.expected_tag_ids is not None:
            payload["expected_tag_ids"] = [int(value) for value in args.expected_tag_ids.split(",") if value]
    return _call(f"{root}/{endpoint}", token, json.dumps(payload).encode(), source=source)


def _arguments() -> argparse.Namespace | None:
    parser = argparse.ArgumentParser(
        description="Search the platform's knowledge bases with the user's personal access token.",
        epilog=(
            f"Key lookup: {ENV_KEY} environment variable, then the credentials file written by "
            "--configure (~/.config/knowledge-search/credentials.json; %APPDATA%\\knowledge-search on Windows)."
        ),
    )
    parser.add_argument(
        "--base-url",
        help="platform address; defaults to the one saved by --configure, then the one baked into this pack",
    )
    parser.add_argument("--configure", action="store_true", help="save the key for --base-url, then exit")
    parser.add_argument("--api-key", help="the key to save with --configure (or pipe it on stdin)")
    parser.add_argument(
        "--list-knowledge-bases",
        choices=sorted(LIST_TYPES),
        help="List knowledge spaces or document libraries the token can see, then exit.",
    )
    parser.add_argument("--cursor", help="next_cursor from a previous listing page.")
    parser.add_argument("--query")
    parser.add_argument("--knowledge-base-id", action="append", type=int)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--name", help="Filter the knowledge space or library list by name.")
    parser.add_argument("--uploadable-only", action="store_true", help="List spaces that accept uploads.")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--plan-folder", metavar="LOCAL_DIR", help="List the local upload tree without sending files.")
    actions.add_argument("--find-files", metavar="KEYWORD", help="Search a space for existing files and folders.")
    actions.add_argument("--list-folders", action="store_true")
    actions.add_argument("--file-status", action="append", type=int, metavar="FILE_ID")
    actions.add_argument("--list-tags", action="store_true")
    actions.add_argument("--list-recycle-bin", action="store_true")
    actions.add_argument("--trash", action="append", type=int, metavar="RESOURCE_ID")
    actions.add_argument("--restore", action="append", type=int, metavar="RESOURCE_ID")
    actions.add_argument("--create-folder", metavar="NAME")
    actions.add_argument("--upload", metavar="LOCAL_FILE")
    actions.add_argument("--replace-upload", metavar="TOKEN", help="Only after explicit replacement approval.")
    actions.add_argument("--cancel-upload", metavar="TOKEN", help="Cancel this pending duplicate upload.")
    actions.add_argument("--create-tag", metavar="NAME")
    actions.add_argument("--apply-upload-tags", type=int, metavar="FILE_ID",
                         help="Check parsing once and merge prepared tags for a confirmed direct upload.")
    actions.add_argument("--set-tags", type=int, metavar="FILE_ID")
    parser.add_argument("--space-id", type=int)
    parser.add_argument("--parent-id", type=int)
    parser.add_argument("--only-if-untagged", action="store_true", help="Skip an existing duplicate with tags.")
    parser.add_argument("--tag-id", action="append", type=int)
    parser.add_argument("--expected-tag-ids", help="Comma-separated current tag IDs. An empty string means no tags.")
    parser.add_argument("--confirmed", action="store_true", help="Use only when authorized under the skill confirmation rules.")
    args, unknown = parser.parse_known_args()
    if args.only_if_untagged and args.apply_upload_tags is None:
        parser.error("--only-if-untagged requires --apply-upload-tags")
    if unknown:
        # Do not echo unknown tokens: a mistyped --api-key flag would leak the key.
        flags = ", ".join(token for token in unknown if token.startswith("-")) or "(values hidden)"
        print(f"unrecognised arguments: {flags}. See --help.", file=sys.stderr)
        return None
    return args


def main() -> int:
    args = _arguments()
    if args is None:
        return 2
    if args.plan_folder is not None:
        try:
            if not args.plan_folder:
                raise ValueError("A local folder path is required.")
            print(json.dumps(_plan_folder(Path(args.plan_folder)), ensure_ascii=False))
            return 0
        except (ValueError, OSError, RuntimeError) as exc:
            print(exc, file=sys.stderr)
            return 2
    raw_base = args.base_url or _saved_default_base_url() or _default_base_url()
    if not raw_base:
        print(
            "--base-url is required: no platform address was saved by --configure "
            "and this copy of the script has none baked in",
            file=sys.stderr,
        )
        return 2
    try:
        base = _normalize_base_url(raw_base)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2

    try:
        if args.configure:
            return _configure(base, args.api_key)
        token, source = _resolve_key(base)
    except CredentialError as exc:
        print(exc, file=sys.stderr)
        return 2

    space_action = args.find_files or args.list_folders or args.file_status or args.list_tags or args.list_recycle_bin or any(
        value is not None for value in (args.create_folder, args.upload, args.create_tag, args.set_tags, args.apply_upload_tags,
                                       args.trash, args.restore, args.replace_upload, args.cancel_upload)
    )
    if space_action:
        try:
            return _space_operation(args, base, token, source)
        except (ValueError, OSError) as exc:
            print(exc, file=sys.stderr)
            return 2

    if args.list_knowledge_bases:
        params = {"type": LIST_TYPES[args.list_knowledge_bases], "page_size": 50}
        if args.cursor:
            params["cursor"] = args.cursor
        if args.name:
            params["name"] = args.name
        if args.uploadable_only:
            if args.list_knowledge_bases != "space":
                print("--uploadable-only requires --list-knowledge-bases space", file=sys.stderr)
                return 2
            params["uploadable_only"] = "true"
        return _call(f"{base}/api/v2/filelib/?{urlencode(params)}", token, source=source)

    if not args.query or not args.knowledge_base_id:
        print(
            "--query and --knowledge-base-id are required (or use --list-knowledge-bases / --configure)",
            file=sys.stderr,
        )
        return 2
    body = json.dumps(
        {
            "query": args.query,
            "knowledge_base_ids": args.knowledge_base_id,
            "top_k": args.top_k,
        }
    ).encode("utf-8")
    return _call(f"{base}/api/v2/filelib/retrieve", token, body, source=source)


if __name__ == "__main__":
    raise SystemExit(main())
