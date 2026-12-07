"""Owner-installed narrowing constraints, evaluated before identity shortcuts.

An empty registry preserves existing behavior. Permission never imports business
modules: API/worker composition installs the owning application callback.
"""

from collections.abc import Awaitable, Callable

Constraint = Callable[..., Awaitable[bool]]
_constraints: dict[str, Constraint] = {}


def register_business_constraint(name: str, constraint: Constraint):
    _constraints[name] = constraint


async def business_constraints_allow(actor, resource_type: str, resource_id: str, action: str) -> bool:
    for constraint in tuple(_constraints.values()):
        if not await constraint(actor=actor, resource_type=resource_type, resource_id=str(resource_id), action=action):
            return False
    return True
