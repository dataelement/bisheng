"""Optional caller-owned workspace I/O, independent of the BiSheng application."""

from collections.abc import Mapping
from typing import Protocol


class ExecutorWorkspaceIO(Protocol):
    def prepare(self, call_id: str) -> str:
        """Materialize the call's authorized input view and return its directory."""
        ...

    def stage_file(self, relative_path: str, content: bytes, call_id: str) -> Mapping[str, str | int]:
        """Stage a changed file; return path/hash/size, never a download URL."""
        ...

    def release(self, call_id: str) -> None:
        """Release the disposable local view even after failure or cancellation."""
        ...
