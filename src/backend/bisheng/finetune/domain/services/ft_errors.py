"""Public summaries of FT failures, without echoing request bodies or credentials."""

import json
import re

from bisheng.common.services.failure_context import FailureContextAdapter


def ft_failure_reason(value, fallback: str, *, _depth: int = 0) -> str:
    if _depth > 4:
        return fallback
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError:
            parsed = None
        if isinstance(parsed, (dict, list)):
            return ft_failure_reason(parsed, fallback, _depth=_depth + 1)
        # FT source errors may also name the remote connector's secret fields.
        value = re.sub(
            r"\b(secret[_ -]?key|session[_ -]?token)(['\"]?\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;)]+)",
            r"\1\2***",
            value,
            flags=re.I,
        )
        return FailureContextAdapter.public_text(value) or fallback
    if isinstance(value, dict):
        for key in ("reason", "error", "detail", "message", "data", "status_message"):
            if reason := ft_failure_reason(value.get(key), "", _depth=_depth + 1):
                return reason
    if isinstance(value, list):
        reasons = [ft_failure_reason(item, "", _depth=_depth + 1) for item in value[:5]]
        return "; ".join(reason for reason in reasons if reason)[:500] or fallback
    return fallback


def preflight_failure_details(result) -> dict:
    checks = []
    if isinstance(result, dict) and isinstance(result.get("checks"), list):
        for check in result["checks"][:20]:
            if isinstance(check, dict) and check.get("passed") is False:
                checks.append(
                    {
                        "name": ft_failure_reason(check.get("name"), "check"),
                        "passed": False,
                        "reason": ft_failure_reason(check, "Training preflight failed"),
                    }
                )
    reason = "; ".join(f"{check['name']}: {check['reason']}" for check in checks)[:500]
    return {"checks": checks, "reason": reason or ft_failure_reason(result, "Training preflight failed")}
