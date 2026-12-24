"""File types handled by the PDF and single-image parsing pipeline."""

IMAGE_PARSE_EXTENSIONS = frozenset({"png", "jpg", "jpeg", "bmp"})


def is_parse_image(file_name: str) -> bool:
    _, dot, ext = file_name.rpartition(".")
    return bool(dot) and ext.lower() in IMAGE_PARSE_EXTENSIONS


def supports_parse_eta(file_name: str) -> bool:
    return file_name.lower().endswith(".pdf") or is_parse_image(file_name)
