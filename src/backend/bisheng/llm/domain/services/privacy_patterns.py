"""Adapted from yetone/magpie internal/redact @ 1fadd27c38 (MIT, see MAGPIE-LICENSE.txt)."""

import re

# Keep BiSheng's eight independently configurable categories.
_FIELD_NAMES = {
    "PASSWORD": r"pass(?:word|wd|phrase)?|pwd|密码|密碼|口令|パスワード|비밀번호",
    "TOKEN": r"token|authorization|cookie|令牌",
    "API_KEY": r"api[ _-]?key|access[_-]?key(?:_id)?|secret|credential|x-auth-(?:user-service-)?key|密钥|密鑰",
    "PRIVATE_KEY": r"private[_-]?key",
}
_NAMES = {kind: re.compile(rf"(?:^|[_.-])(?:{name})$", re.I) for kind, name in _FIELD_NAMES.items()}


def secret_kind(key: str) -> str | None:
    key = re.sub(r"([a-z])([A-Z])", r"\1_\2", key)
    return next((kind for kind, pattern in _NAMES.items() if pattern.search(key)), None)


def secret_value(value: str) -> bool:
    return bool(value.strip("*xX.")) and not value.startswith(
        ("\x24{", "<", "{{", "process.env.", "env.", "os.getenv(", "~/", "/Users/", "/home/")
    )


def _assignment(kind: str) -> str:
    return (
        rf"""(?i:(?<![a-z0-9])(?:{_FIELD_NAMES[kind]})["']?[ \t]*(?:[:=\uff1a]|是|为|為)[ \t]*)"""
        r"""(?:"(?P<value>(?:\\.|[^"\\\r\n])+)"|'(?P<value>(?:\\.|[^'\\\r\n])+)'|(?P<value>[^\s,;'"\uff0c。\uff1b]+))"""
    )


_KEY = (
    r"(?<![a-zA-Z0-9_-])(?:sk-[A-Za-z0-9_-]{16,}|[a-z]{2,4}_sk_[A-Za-z0-9_-]{20,}|ark-[A-Za-z0-9_-]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,}|glpat-[A-Za-z0-9_-]{20,}"
    r"|AIza[0-9A-Za-z_-]{35}|xox[abposr]-[0-9A-Za-z-]{10,}|(?:sk|rk)_live_[0-9A-Za-z]{20,}"
    r"|(?:AKIA|ASIA)[0-9A-Z]{16}|hf_[A-Za-z0-9]{30,}|gsk_[A-Za-z0-9]{40,}|xai-[A-Za-z0-9]{40,}"
    r"|npm_[A-Za-z0-9]{36}|pypi-[A-Za-z0-9_-]{50,}|dop_v1_[a-f0-9]{64}|SG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}"
    r"|cf(?:ut|at|k|oat)_[A-Za-z0-9_-]{40,}|v1\.0-[A-Za-z0-9]{16,}-[A-Za-z0-9]{40,})(?![a-zA-Z0-9_-])"
)
_URL_PASSWORD = r"""(?<![A-Za-z0-9+.-])[A-Za-z][A-Za-z0-9+.-]*://[^\s:@/?#"'<>]*:(?P<value>[^\s@/?#"'<>]+)@"""
_TOKEN = (
    r"""(?i:(?:authorization|cookie)["']?[ \t]*[:=][ \t]*["']?)(?P<value>[^"'\r\n]+)|"""
    r"(?i:(?<![a-z0-9])bearer[ \t]+)(?P<value>[A-Za-z0-9._~+/-]{8,}=*)"
    r"|eyJ[A-Za-z0-9_-]{8,}\.([A-Za-z0-9_-]{8,})\.[A-Za-z0-9_-]{8,}|eyJhIjoi[A-Za-z0-9+/_-]{40,}={0,2}"
)
# Avoid swallowing Chinese prose, URI userinfo, and the beginning of a longer identifier.
_EMAIL = (
    r"(?<![a-zA-Z0-9._%+-])(?<![a-zA-Z][a-zA-Z0-9+.-]*://[^\s/@?#]*)"
    r"[A-Za-z0-9._%+-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.[a-zA-Z]{2,}(?![a-zA-Z0-9_-]|\.[a-zA-Z0-9_])"
)
_FILE_SUFFIXES = frozenset(
    "jpg jpeg png gif webp svg heic heif avif bmp ico tif tiff pdf mov mp4 mkv webm mp3 wav json yaml yml txt csv "
    "doc docx xls xlsx ppt pptx zip gz py js ts fixture parametrize asyncio dataclass cache".split()
)


def valid_email(value: str) -> bool:
    local, host = value.lower().rsplit("@", 1)
    labels = host.split(".")
    if any(len(label) > 63 or label.startswith("-") or label.endswith("-") for label in labels):
        return False
    if host in {"agents.md", "claude.md", "readme.md"} or local == "git":
        return False
    # Do not drop a real address embedded in an exported filename.
    return labels[-1] not in _FILE_SUFFIXES or (
        len(labels) > 2
        and labels[-2] not in _FILE_SUFFIXES
        and labels[-2].isalpha()
        and len(labels[-2]) >= 2
        and labels[0] != "pytest"
    )


BUILTINS = {
    "API_KEY": _KEY + "|" + _assignment("API_KEY"),
    "PRIVATE_KEY": r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----[\s\S]+?-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----|"
    + _assignment("PRIVATE_KEY"),
    "TOKEN": _TOKEN + "|" + _assignment("TOKEN"),
    "PASSWORD": _URL_PASSWORD + "|" + _assignment("PASSWORD"),
    "EMAIL": _EMAIL,
    "BANK_CARD": r"(?<!\d)[1-9](?:[ -]?[0-9]){15,18}(?!\d)",
    "ID_CARD": r"(?<!\d)[1-9][0-9]{5}(?:18|19|20)[0-9]{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12][0-9]|3[01])[0-9]{3}[0-9Xx](?!\d)",
    "PHONE": r"(?<!\d)1[3-9][0-9]{9}(?!\d)",
}
