"""Text redaction state owned by one tenant's active model turn."""

import hashlib
import hmac
import html
import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from time import monotonic
from urllib.parse import quote

import regex

from bisheng.llm.domain.services.privacy_patterns import secret_kind, secret_value

# Magpie restore / partialTail, adapted to tenant-specific base36 tags.
_OPEN = r"(?:\\?\{|%7b|&#123;|&#x7b;|&lbrace;)"
_CLOSE = r"(?:\\?\}|%7d|&#125;|&#x7d;|&rbrace;)"
_SPACE = r"(?:[ \t]|%20){0,8}"
_BODY = r"(?P<kind>[a-z0-9_]{1,27})_(?P<hash>[a-z0-9]{8})"
_PLACEHOLDER = regex.compile(
    rf"(?:(?P<open>{_OPEN}{{1,2}}){_SPACE}|(?<![a-z0-9_])){_BODY}"
    rf"(?:(?P<close>{_SPACE}{_CLOSE}{{1,2}})|(?![a-z0-9_]))",
    regex.I | regex.ASCII,
)
_INCOMPLETE = regex.compile(rf"{_OPEN}{{1,2}}{_SPACE}[a-z0-9_]{{1,27}}_[a-z0-9]{{0,8}}", regex.I | regex.ASCII)
_BASE36 = "0123456789abcdefghijklmnopqrstuvwxyz"


class RedactionAction(StrEnum):
    MASK = "mask"
    WARN = "warn"
    BLOCK = "block"


@dataclass(frozen=True)
class RedactionRule:
    kind: str
    pattern: regex.Pattern
    action: RedactionAction
    validate: Callable[[str], bool] | None = None

    @classmethod
    def compile(
        cls, kind: str, expression: str, action: RedactionAction, *, validate: Callable[[str], bool] | None = None
    ) -> "RedactionRule":
        if not re.fullmatch(r"[A-Z0-9_]{1,27}", kind):
            raise ValueError("Invalid redaction rule type")
        return cls(kind, regex.compile(expression), action, validate)


@dataclass(frozen=True)
class RedactionHit:
    kind: str
    action: RedactionAction
    start: int
    end: int


@dataclass(frozen=True)
class RedactionResult:
    text: str
    hits: tuple[RedactionHit, ...]
    exempt_spans: tuple[tuple[int, int], ...] = ()

    def audit_context(self, original: str) -> str:
        if not self.exempt_spans or not self.hits:
            return original
        # Exemptions permit model delivery only. Preserve offsets for neighboring audit hits.
        chars = list(original)
        for start, end in self.exempt_spans:
            chars[start:end] = ["*"] * (end - start)
        return "".join(chars)

    @property
    def blocked(self) -> bool:
        return any(hit.action == RedactionAction.BLOCK for hit in self.hits)


class TurnRedaction:
    def __init__(self, tenant_key: bytes, rules: tuple[RedactionRule, ...], exemptions: frozenset[str] = frozenset()):
        self._key = tenant_key
        self._rules = rules
        self._exemptions = exemptions
        self._values: dict[str, str] = {}
        self._cache: dict[tuple[str | None, str], RedactionResult] = {}
        # Context-dependent credentials can recur without their field names in a tool result.
        self.known_count = 0
        self._known: dict[str, dict[str, str]] = {}
        self._actions = {rule.kind: rule.action for rule in rules}
        self._prefix = regex.compile(
            rf"(?:{_OPEN}{{1,2}}{_SPACE})?(?:{'|'.join(self._actions)})_[a-z0-9]{{8}}{_SPACE}{_CLOSE}{{2}}",
            regex.I | regex.ASCII,
        )

    def redact(self, text: str, *, timeout: float, field: str = "") -> RedactionResult:
        """Use the remaining request scan budget for one text field."""
        kind = secret_kind(field) if field else None
        cache_key = (kind, text)
        if timeout <= 0:
            raise TimeoutError("Privacy rule scanning timed out")
        if cache_key in self._cache:
            return self._cache[cache_key]

        deadline = monotonic() + timeout
        hits = []
        exempt_spans = []
        if kind in self._actions and text and secret_value(text):
            if self._exemptions and exemption_digest(self._key, text) in self._exemptions:
                exempt_spans.append((0, len(text)))
            else:
                hits.append(RedactionHit(kind, self._actions[kind], 0, len(text)))
        for rule in self._rules:
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError("Privacy rule scanning timed out")
            for match in rule.pattern.finditer(text, timeout=remaining):
                group = (
                    "value"
                    if rule.kind in {"TOKEN", "PASSWORD", "API_KEY", "PRIVATE_KEY"}
                    and "value" in rule.pattern.groupindex
                    and match.start("value") >= 0
                    else 0
                )
                start, end = match.span(group)
                value = match.group(group)
                if start == end or (rule.validate and not rule.validate(value)):
                    continue
                if self._exemptions and exemption_digest(self._key, value) in self._exemptions:
                    exempt_spans.append((start, end))
                    continue
                hits.append(RedactionHit(rule.kind, rule.action, start, end))

        # A new credential can make a previously clean history entry sensitive.
        # Only invalidate for newly learned credentials, never for ordinary emails/phones.
        learned = []
        for hit in hits:
            if (
                hit.kind in {"PASSWORD", "TOKEN", "API_KEY", "PRIVATE_KEY"}
                and hit.action == RedactionAction.MASK
                and hit.end - hit.start >= 8
            ):
                value = text[hit.start : hit.end]
                bucket = self._known.setdefault(value[:8], {})
                if value not in bucket:
                    bucket[value] = hit.kind
                    self.known_count += 1
                    learned.append(value)
        if learned:
            for key in tuple(self._cache):
                if monotonic() >= deadline:
                    self._cache.clear()
                    raise TimeoutError("Privacy rule scanning timed out")
                if any(value in key[1] for value in learned):
                    self._cache.pop(key, None)
        if self._known:
            for pos in range(len(text) - 7):
                if pos % 1024 == 0 and monotonic() >= deadline:
                    raise TimeoutError("Privacy rule scanning timed out")
                bucket = self._known.get(text[pos : pos + 8])
                if bucket:
                    for value, known_kind in tuple(bucket.items()):
                        if monotonic() >= deadline:
                            raise TimeoutError("Privacy rule scanning timed out")
                        if text.startswith(value, pos):
                            hits.append(RedactionHit(known_kind, RedactionAction.MASK, pos, pos + len(value)))

        # Each priority pass walks the already selected disjoint intervals once.
        hits.sort(key=lambda hit: (hit.start, -hit.end))
        selected: list[RedactionHit] = []
        for action in (RedactionAction.BLOCK, RedactionAction.MASK, RedactionAction.WARN):
            previous = selected
            selected = []
            index = 0
            for hit in hits:
                if hit.action != action:
                    continue
                if monotonic() >= deadline:
                    raise TimeoutError("Privacy rule scanning timed out")
                while index < len(previous) and previous[index].end <= hit.start:
                    selected.append(previous[index])
                    index += 1
                if index < len(previous) and previous[index].start < hit.end:
                    continue
                if not selected or selected[-1].end <= hit.start:
                    selected.append(hit)
            selected.extend(previous[index:])

        parts = []
        offset = 0
        for hit in selected:
            if monotonic() >= deadline:
                raise TimeoutError("Privacy rule scanning timed out")
            value = text[hit.start : hit.end]
            parts.append(text[offset : hit.start])
            parts.append(self._remember(hit.kind, value) if hit.action == RedactionAction.MASK else value)
            offset = hit.end
        parts.append(text[offset:])
        result = RedactionResult("".join(parts), tuple(selected), tuple(exempt_spans))
        self._cache[cache_key] = result
        return result

    def restore(self, text: str, *, strict: bool = False, field: str = "") -> str:
        if "_" not in text:
            return text

        def substitute(match):
            opening = match["open"] or ""
            closing = match["close"] or ""
            token = "{{" + match["kind"].upper() + "_" + match["hash"].lower() + "}}"
            value = self._values.get(token)
            if value is None:
                if strict and (opening or closing or match["kind"].upper() in self._actions):
                    raise ValueError("Unknown privacy placeholder")
                return match[0]
            if strict and bool(opening) != bool(closing):
                raise ValueError("Incomplete privacy placeholder")
            if opening.startswith("%"):
                return quote(value, safe="")
            if opening.startswith("&"):
                return html.escape(value)
            if opening == "{" and not closing:
                return match[0].split(match["kind"])[0] + value
            return value

        if strict:
            # Inspect the model's input only. An original secret can itself contain braces.
            for fragment in _INCOMPLETE.finditer(text):
                if not _PLACEHOLDER.match(text, fragment.start()):
                    raise ValueError("Incomplete privacy placeholder")
        return _PLACEHOLDER.sub(substitute, text)

    def token(self, kind: str, value: str) -> str:
        digest = hmac.digest(self._key, f"{kind}\0{value}".encode(), hashlib.sha256)
        number = int.from_bytes(digest, "big")
        letters = []
        while number:
            number, digit = divmod(number, 36)
            letters.append(_BASE36[digit])
        suffix = "".join(reversed(letters))[:8].zfill(8)
        return f"{{{{{kind}_{suffix}}}}}"

    def _remember(self, kind, value):
        token = self.token(kind, value)
        if self._values.setdefault(token, value) != value:
            raise ValueError("Privacy placeholder collision")
        return token


def exemption_digest(key: bytes, value: str) -> str:
    return hmac.digest(key, b"allowlist\0" + value.encode(), "sha256").hex()


class StreamingText:
    """Retain only the trailing fragment that could be a privacy token."""

    def __init__(self, turn: TurnRedaction):
        self.turn = turn
        self.pending = ""

    def push(self, text: str) -> str:
        text = self.pending + text
        self.pending = ""
        if not self.turn._values:
            return text
        # Only hold a possible suffix. Encoded braces need more room on the wire.
        for start in range(max(0, len(text) - 96), len(text)):
            char = text[start]
            if char not in "{\\%&":
                if start and text[start - 1].isascii() and (text[start - 1].isalnum() or text[start - 1] == "_"):
                    continue
                if not char.isascii() or not (char.isalnum() or char == "_"):
                    continue
            suffix = text[start:]
            if len(suffix) >= 40 and not suffix.startswith(("%", "&", "\\")):
                continue
            match = self.turn._prefix.fullmatch(suffix, partial=True)
            if match is not None and match.partial:
                self.pending = suffix
                text = text[:start]
                break
            if match is not None:
                break
        return self.turn.restore(text)

    def finish(self) -> str:
        text, self.pending = self.pending, ""
        return self.turn.restore(text)
