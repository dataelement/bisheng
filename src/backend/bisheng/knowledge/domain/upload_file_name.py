"""The original source name used by upload-type policy before legacy trimming."""

from pathlib import Path
from urllib.parse import unquote, urlsplit


def upload_type_source_name(file_name: str | None, file_url) -> str:
    """Preserve spaces for GUI suffix parity; URL separators share server rules."""
    return file_name or Path(unquote(urlsplit(str(file_url)).path).replace("\\", "/")).name
