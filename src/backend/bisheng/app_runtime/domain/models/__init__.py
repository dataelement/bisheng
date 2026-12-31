"""Register the runtime-delivery persistence graph before tenant discovery."""

from .external_app import ExternalAppLink
from .runtime_delivery import RUNTIME_TABLES
from .runtime_host_isolation import RuntimeHostIsolationReport
from .runtime_kubernetes import KUBERNETES_TABLES

__all__ = ["KUBERNETES_TABLES", "RUNTIME_TABLES", "ExternalAppLink", "RuntimeHostIsolationReport"]
