"""Plain words for connection errors in INF reasons.

Driver error text can contain URLs with passwords, so a reason never echoes it. This reads the
error type and message only to pick one of a few fixed phrases.
"""

# ruff: noqa: RUF001  # phrases are Chinese text for administrators

_PATTERNS = (
    (("timeout", "timed out"), "连接超时"),
    (("access denied", "authentication", "auth", "password", "unauthorized", "wrongpass"), "账号或口令不对"),
    (("refused",), "连接被拒绝，服务可能没有启动"),
    (("name or service not known", "nodename nor servname", "getaddrinfo", "gaierror"), "主机名解析不了"),
    (("unknown database",), "数据库不存在"),
    (("ssl", "certificate"), "证书校验没通过"),
    (("connect",), "网络连不通"),
)


def error_text(e: BaseException) -> str:
    """A short plain phrase for ``e``; the error type name only when nothing matches."""
    if isinstance(e, PermissionError):
        return "没有读写权限"
    if isinstance(e, FileNotFoundError):
        return "文件或目录不存在"
    text = f"{type(e).__name__} {str(e)[:500]}".lower()
    for words, phrase in _PATTERNS:
        if any(word in text for word in words):
            return phrase
    return f"错误类型 {type(e).__name__}"
