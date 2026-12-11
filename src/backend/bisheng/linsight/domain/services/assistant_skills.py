"""ID-based disclosure without the SDK's name-based skill discovery."""

from deepagents.middleware._utils import append_to_system_message
from langchain.agents.middleware import AgentMiddleware


class AssistantSkillsMiddleware(AgentMiddleware):
    def __init__(self, snapshots):
        self.snapshots = tuple(snapshots)

    def render(self):
        if not self.snapshots:
            return ""
        rows = [
            "## Configured skills",
            "Read each selected skill's SKILL.md before use. Files are read-only; save changed inputs as new files under output/.",
        ]
        for item in self.snapshots:
            rows.append(
                f"- {item.display_name} ({item.kind}, skill_id={item.skill_id}): {item.description}\n  /{item.path}/SKILL.md"
            )
        rows.append(
            "Package-relative references use that skill's directory. Unique names also have /skills/<name>/ aliases. If names collide, use the by-id path for file tools and pass skill_id to bisheng_code_interpreter; never choose another same-named package implicitly."
        )
        return "\n".join(rows)

    def wrap_model_call(self, request, handler):
        text = self.render()
        return (
            handler(request.override(system_message=append_to_system_message(request.system_message, text)))
            if text
            else handler(request)
        )

    async def awrap_model_call(self, request, handler):
        text = self.render()
        return (
            await handler(request.override(system_message=append_to_system_message(request.system_message, text)))
            if text
            else await handler(request)
        )
