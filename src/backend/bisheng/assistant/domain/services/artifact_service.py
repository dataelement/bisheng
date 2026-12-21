"""Select real deliverables without promoting originals or system offloads."""

from bisheng.assistant.domain.schemas.runtime import WorkspaceFileWrite


class ArtifactService:
    @staticmethod
    def select(writes: list[WorkspaceFileWrite], baseline: dict[str, str]) -> list[WorkspaceFileWrite]:
        eligible = [
            file for file in writes if file.role == "output" and baseline.get(file.relative_path) != file.content_hash
        ]
        output = [file for file in eligible if file.relative_path.startswith("output/")]
        return output or [file for file in eligible if file.relative_path not in baseline]
