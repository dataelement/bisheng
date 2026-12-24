"""Persistent node-scoped proof; never accept manager readiness as host proof."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address, ip_network

from sqlmodel import select

from bisheng.app_runtime.domain.models.runtime_host_isolation import RuntimeHostIsolationReport
from bisheng.app_runtime.domain.repositories.runtime_delivery_repository import RuntimeConflict
from bisheng.app_runtime.domain.services.runtime_protocol import content_digest
from bisheng.core.database import get_async_db_session

REQUIRED = frozenset(
    {
        "ipv4_bridge",
        "rules_read_back",
        "egress_allowed",
        "host_gateway_denied",
        "host_published_denied",
        "ingress_reply_allowed",
    }
)


def descriptor_matches(expected, actual):
    """Only current proxy/ingress addresses may differ from the registered topology."""
    if not isinstance(expected, dict) or not isinstance(actual, dict) or not expected.get("networks"):
        return False
    normalized = deepcopy(actual)
    try:
        for network, registered in zip(normalized["networks"], expected["networks"], strict=True):
            subnet = ip_network(registered["subnet"], strict=True)
            if subnet.version != 4:
                return False
            reserved = {subnet.network_address, subnet.broadcast_address, ip_address(registered["gateway"])}
            proxy = network["proxy_ip"]
            if not isinstance(proxy, str) or ip_address(proxy) not in subnet or ip_address(proxy) in reserved:
                return False
            reserved.add(ip_address(proxy))
            network["proxy_ip"] = registered["proxy_ip"]
            for peer, original in zip(network.get("ingress", []), registered.get("ingress", []), strict=True):
                address = peer["ip"]
                if not isinstance(address, str) or ip_address(address) not in subnet or ip_address(address) in reserved:
                    return False
                reserved.add(ip_address(address))
                peer["ip"] = original["ip"]
    except (KeyError, TypeError, ValueError):
        return False
    return normalized == expected


def report_matches(row, expected):
    descriptor = row.descriptor
    if descriptor is None:
        return row.config_digest == expected.get("config_digest")
    registered = expected.get("descriptor")
    return (
        content_digest(registered) == expected.get("config_digest")
        and content_digest(descriptor) == row.config_digest
        and descriptor_matches(registered, descriptor)
    )


class HostIsolationRepository:
    def __init__(self, factory=get_async_db_session):
        self.factory = factory

    async def accept(self, identity, body, expected):
        if not expected or (body["engine_id"], body["network_id"]) != (
            expected.get("engine_id"),
            expected.get("network_id"),
        ):
            raise RuntimeConflict("host_isolation_binding_mismatch")
        descriptor = body.get("descriptor")
        if descriptor is None:
            matches = body["config_digest"] == expected.get("config_digest")
        else:
            matches = content_digest(descriptor) == body["config_digest"]
            if body["status"] == "valid":
                registered = expected.get("descriptor")
                matches = (
                    matches
                    and content_digest(registered) == expected.get("config_digest")
                    and descriptor_matches(registered, descriptor)
                )
        if not matches:
            raise RuntimeConflict("host_isolation_binding_mismatch")
        now = datetime.utcnow()
        try:
            checked = datetime.fromisoformat(body["checked_at"].replace("Z", "+00:00"))
            if checked.tzinfo is None:
                raise ValueError("timezone required")
            checked = checked.astimezone(UTC).replace(tzinfo=None)
        except (ValueError, TypeError) as exc:
            raise RuntimeConflict("host_isolation_report_stale") from exc
        if abs((now - checked).total_seconds()) > 30:
            raise RuntimeConflict("host_isolation_report_stale")
        if set(body["checks"]) - REQUIRED:
            raise RuntimeConflict("host_isolation_proof_incomplete")
        if body["status"] == "valid" and (
            set(body["checks"]) != REQUIRED or any(v is not True for v in body["checks"].values())
        ):
            raise RuntimeConflict("host_isolation_proof_incomplete")
        async with self.factory() as session:
            row = (
                await session.exec(
                    select(RuntimeHostIsolationReport)
                    .where(RuntimeHostIsolationReport.id == identity.node_id)
                    .with_for_update()
                )
            ).first()
            if row and body["revision"] <= row.revision:
                raise RuntimeConflict("host_isolation_revision_stale")
            values = {
                k: body[k]
                for k in ("engine_id", "network_id", "config_digest", "rule_digest", "revision", "status", "checks")
            }
            values["descriptor"] = deepcopy(descriptor)
            # MySQL DATETIME can round fractional seconds into the future and block routing.
            checked_at = now.replace(microsecond=0)
            values.update(checked_at=checked_at, valid_until=checked_at + timedelta(seconds=60))
            if row is None:
                row = RuntimeHostIsolationReport(id=identity.node_id, **values)
            else:
                for key, value in values.items():
                    setattr(row, key, value)
            session.add(row)
            await session.commit()
            return {"node_id": row.id, "revision": row.revision, "valid_until": row.valid_until}

    @staticmethod
    async def require(session, node, expected):
        if node is None:
            raise RuntimeConflict("host_isolation_unavailable")
        if node.executor_kind != "docker":
            return None
        row = (
            await session.exec(select(RuntimeHostIsolationReport).where(RuntimeHostIsolationReport.id == node.id))
        ).first()
        now = datetime.utcnow()
        if (
            not expected
            or not row
            or row.status != "valid"
            or row.valid_until <= now
            or row.checked_at > now
            or row.engine_id != node.engine_id
            or row.engine_id != expected.get("engine_id")
            or row.network_id != expected.get("network_id")
            or not report_matches(row, expected)
            or set(row.checks) != REQUIRED
            or not all(v is True for v in row.checks.values())
        ):
            raise RuntimeConflict("host_isolation_unavailable")
        return row
