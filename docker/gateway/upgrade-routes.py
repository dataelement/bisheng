"""Render only the route list for a legacy Gateway, never its credentials."""

import sys
from pathlib import Path

import yaml


def routes(path):
    return yaml.safe_load(Path(path).read_bytes())["spring"]["cloud"]["gateway"][
        "routes"
    ]


def one(items, name):
    (match,) = (item for item in items if item["id"] == name)
    return match


def upgrade(current, template):
    # Spring replaces lists across configuration files. Keep site-specific
    # routes and the local upstream, without bypassing extra site filters.
    http = one(current, "bisheng-http")
    upload = one(template, "bisheng-ft-upload").copy()
    upload["uri"] = http["uri"]
    if any(item["id"] == upload["id"] for item in current):
        if (
            one(current, upload["id"]) != upload
            or http.get("order", 0) <= upload["order"]
        ):
            raise ValueError
        return
    standard = one(template, "bisheng-http")
    if (
        http.get("filters") != standard["filters"]
        or http.get("predicates") != standard["predicates"]
    ):
        raise ValueError
    # Gateway sorts routes stably by order. Split only the existing fallback,
    # keeping earlier site policies ahead of both routes, including ties.
    upload["order"] = http.get("order", 0)
    current.insert(current.index(http), upload)
    yaml.safe_dump(
        {"spring": {"cloud": {"gateway": {"routes": current}}}},
        sys.stdout,
        sort_keys=False,
    )


if __name__ == "__main__":
    try:
        upgrade(routes(sys.argv[1]), routes(sys.argv[2]))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, yaml.YAMLError):
        # PyYAML exceptions can include source data.
        sys.exit(
            "Cannot merge Gateway routes. Check bisheng-http and bisheng-ft-upload."
        )
