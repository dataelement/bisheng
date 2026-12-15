"""Shared file semantics over committed pointers plus one run's immutable writes."""

import asyncio
import shutil
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path
from threading import RLock

from deepagents.backends.protocol import (
    EditResult,
    FileDownloadResponse,
    FileInfo,
    FileUploadResponse,
    LsResult,
    ReadResult,
    WriteResult,
)

from bisheng.assistant.domain.schemas.runtime import WorkspaceFileWrite, WorkspaceRun
from bisheng.linsight.domain.services.workspace_backend import WorkspaceBackend


def file_role(path):
    root = path.split("/", 1)[0]
    if root in {"uploads", "skills"}:
        return "input" if root == "uploads" else "skill"
    if root in {"tool_result", "large_tool_results", "large_tool_result"}:
        return "tool_result"
    if root in {"history", "conversation_history"}:
        return "history"
    if root in {"scratch", "temp", "tmp"} or any(part.startswith(".") for part in path.split("/")):
        return "temp"
    return "output"


def is_skill_secret(path):
    parts = path.split("/")
    if len(parts) < 3 or parts[0] != "skills":
        return False
    offset = 4 if len(parts) >= 5 and parts[1] == "by-id" and parts[2].isdigit() else 2
    return len(parts) > offset and parts[offset] == "secrets"


class AssistantWorkspaceBackend(WorkspaceBackend):
    def __init__(self, *, run: WorkspaceRun, store, committed, check_live, file_dir):
        self.run, self.store, self.check_live = run, store, check_live
        self.committed = {file.relative_path: file for file in committed}
        self.writes: dict[str, WorkspaceFileWrite] = {}
        self.skill_files: dict[str, Path | bytes] = {}
        self.skill_aliases: dict[str, str] = {}
        self.ambiguous_skills: dict[str, list[int]] = {}
        self._write_lock = RLock()
        super().__init__(
            workspace_prefix=f"assistant-workspace/{run.tenant_id}/{run.workspace_id}",
            file_dir=str(file_dir),
            create_cache_dir=False,
        )

    @property
    def baseline(self):
        return {path: file.content_hash for path, file in self.committed.items()}

    def _readonly(self, path):
        existing = self.writes.get(path) or self.committed.get(path)
        return file_role(path) in {"input", "skill"} or (
            existing is not None and existing.role in {"input", "parsed", "skill"}
        )

    def put_file(self, path: str, content: bytes, *, role=None, trusted=False):
        path = self._ws_rel(path)
        if not path or any(len(part) > 255 for part in path.split("/")):
            raise ValueError("Invalid file path")
        self.check_live()
        if not trusted and self._readonly(path):
            raise ValueError("Input and skill files are read-only; save a new output file")
        data = self._to_bytes(content)
        digest = sha256(data).hexdigest()
        key = f"{self.workspace_prefix}/runs/{self.run.run_id}/{digest}/{path}"
        # A late producer can create garbage, but can never mutate a published object.
        producer = self.store.producing(self.workspace_prefix) if hasattr(self.store, "producing") else nullcontext()
        with producer:
            # Register before the last live check. A closed-workspace sweep can
            # then wait for every in-flight put, even if it has no object yet.
            self.check_live()
            self.store.put(key, data)
        self.check_live()
        self._cache_write(path, data)
        actual_role = role or file_role(path)
        warning = None
        if actual_role == "output":
            from bisheng.linsight.domain.utils import deliverable_format_error

            if deliverable_format_error({"file_name": path, "file_path": str(self._cache_path(path))}):
                warning = "format_mismatch"
        record = WorkspaceFileWrite(path, key, digest, len(data), actual_role, warning)
        with self._write_lock:
            self.writes[path] = record
        return record

    def _minio_put_sync(self, rel_path, data):
        self.put_file(rel_path, data)

    def _skill_path(self, path):
        for alias, target in self.skill_aliases.items():
            if path == alias or path.startswith(alias + "/"):
                return target + path[len(alias) :]
        for name, ids in self.ambiguous_skills.items():
            if path.startswith(f"skills/{name}/"):
                raise ValueError(f"Ambiguous skill {name}; use skills/by-id/<skill_id>/{name}/. Configured IDs: {ids}")
        return path

    def _materialize(self, rel_path):
        self.check_live()
        rel_path = self._skill_path(rel_path)
        if is_skill_secret(rel_path):
            return None
        skill = self.skill_files.get(rel_path)
        if skill is not None:
            return skill.read_bytes() if isinstance(skill, Path) else skill
        record = self.writes.get(rel_path) or self.committed.get(rel_path)
        if record is None:
            return None
        try:
            data = self.store.get(record.object_key)
        except FileNotFoundError:
            return None
        if data is not None:
            self._cache_write(rel_path, data)
        return data

    def write(self, file_path, content):
        try:
            path = self._ws_rel(file_path)
            self.put_file(path, self._canonicalize_citation_bytes(path, self._to_bytes(content)))
            return WriteResult(path="/" + path)
        except ValueError as error:
            return WriteResult(error=str(error))

    def read(self, file_path, offset=0, limit=2000):
        try:
            path = self._ws_rel(file_path)
            if is_skill_secret(path):
                return ReadResult(
                    error="Skill credentials are only accessible inside the code interpreter; never print them"
                )
            return super().read(file_path, offset, limit)
        except ValueError as error:
            return ReadResult(error=str(error))

    def edit(self, file_path, old_string, new_string, replace_all=False):
        try:
            if self._readonly(self._ws_rel(file_path)):
                return EditResult(error="Input and skill files are read-only; save a new output file")
            return super().edit(file_path, old_string, new_string, replace_all)
        except ValueError as error:
            return EditResult(error=str(error))

    def ls(self, path=""):
        self.check_live()
        prefix = self._ws_rel(path) if path else ""
        records = {**self.committed, **self.writes}
        sizes = {key: file.size for key, file in records.items()}
        sizes.update(
            {
                key: (value.stat().st_size if isinstance(value, Path) else len(value))
                for key, value in self.skill_files.items()
            }
        )
        for alias, target in self.skill_aliases.items():
            sizes.update(
                {alias + key[len(target) :]: size for key, size in list(sizes.items()) if key.startswith(target + "/")}
            )
        return LsResult(
            entries=[
                FileInfo(path="/" + key, is_dir=False, size=size)
                for key, size in sorted(sizes.items())
                if not prefix or key == prefix or key.startswith(prefix.rstrip("/") + "/")
            ]
        )

    def _file_entry(self, rel_path):
        entries = self.ls(rel_path).entries
        return LsResult(entries=[entry for entry in entries if entry["path"] == "/" + rel_path.rstrip("/")])

    def upload_files(self, files):
        result = []
        for path, content in files:
            try:
                record = self.put_file(path, content)
                result.append(FileUploadResponse(path="/" + record.relative_path))
            except ValueError:
                result.append(FileUploadResponse(path=path, error="permission_denied"))
        return result

    def download_files(self, paths):
        result = []
        for path in paths:
            try:
                rel = self._ws_rel(path)
                if is_skill_secret(rel):
                    result.append(FileDownloadResponse(path=path, error="permission_denied"))
                    continue
                content = self._materialize(rel)
                result.append(
                    FileDownloadResponse(
                        path=path, content=content, error=None if content is not None else "file_not_found"
                    )
                )
            except ValueError:
                result.append(FileDownloadResponse(path=path, error="invalid_path"))
        return result

    async def awrite(self, file_path, content):
        return await asyncio.to_thread(self.write, file_path, content)

    async def aread(self, file_path, offset=0, limit=2000):
        return await asyncio.to_thread(self.read, file_path, offset, limit)

    def cleanup(self):
        try:
            shutil.rmtree(self.file_dir)
        except FileNotFoundError:
            return
