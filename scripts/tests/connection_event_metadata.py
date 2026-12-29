"""Synthetic browser fixture metadata contract; no requests or credential values."""
import re


def review_gap_policy(scenario):
    policies = {
        'manual-repeat': {'collector_status': 204, 'manual_clicks': 2},
        'collector-404': {'collector_status': 404, 'manual_clicks': 1},
        'collector-429': {'collector_status': 429, 'manual_clicks': 1},
        'collector-disconnect': {'collector_status': 0, 'manual_clicks': 1},
    }
    if scenario not in policies:
        raise ValueError('Unknown local review scenario')
    return dict(policies[scenario])


def content_type_allowed(value):
    return isinstance(value, str) and re.fullmatch(
        r'text/plain(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?', value, re.IGNORECASE
    ) is not None


def metadata_checks(rows, origin, attempt, source):
    return {
        'payload_keys_exact': all(set(row['data']) == {'attempt_id', 'event', 'source'} for row in rows),
        'attempt_matches': all(row['data']['attempt_id'] == attempt for row in rows),
        'source_matches': all(row['data']['source'] == source for row in rows),
        'cookie_absent': all(row['cookie_present'] is False for row in rows),
        'referrer_absent': all(row['referrer_present'] is False for row in rows),
        'content_type_valid': all(content_type_allowed(row['content_type']) for row in rows),
        'origin_exact': all(row['origin'] == origin for row in rows),
    }


def required_failures(checks, browser):
    # WebKit's raw same-origin Cookie is an observed browser difference, not
    # evidence of gateway stripping. No other transport/payload check is exempt.
    return [name for name, passed in checks.items() if not passed
            and not (browser == 'webkit' and name == 'cookie_absent')]
