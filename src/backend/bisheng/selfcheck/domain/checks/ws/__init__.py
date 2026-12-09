"""User workbench (WS) checks (F001 T019). ``registry.load_all`` imports this package; it imports the modules.

The sweeper removes what a run that died before its cleanups left under the bot:
conversations, memories and ``selfcheck-`` personal skills. It runs before the bot is
enabled again, so it uses only owner checks, never permission checks. Assistants,
channels and knowledge spaces named ``selfcheck_`` need permission checks; if a dead
run left one behind, an administrator deletes it by its name.
"""

from bisheng.selfcheck.domain.checks.ws import apps, channel, chat, knowledge, linsight, memory, probes  # noqa: F401
from bisheng.selfcheck.domain.services.cleanup import Cleanup, Retained

SKILL_PREFIX = "selfcheck-"


async def _bot_payload():
    from bisheng.common.dependencies.user_deps import UserPayload
    from bisheng.common.errcode.selfcheck import SelfcheckBotNameTakenError
    from bisheng.selfcheck.domain.services.bot_account import _find_bot

    try:
        user = await _find_bot()
    except SelfcheckBotNameTakenError:
        return None
    return UserPayload(user_id=user.user_id, user_name=user.user_name) if user else None


async def sweep() -> list[Retained]:
    from bisheng.database.models.session import MessageSessionDao

    bot = await _bot_payload()
    if bot is None:
        return []
    for row in await MessageSessionDao.afilter_session(user_ids=[bot.user_id], include_delete=False):
        await chat.c.delete_conversation(bot, row.chat_id)
    for skill in await linsight.personal_skills(bot):
        if skill.name.startswith(SKILL_PREFIX):
            await linsight.delete_personal_skill(bot, skill.id)
    await memory.memory_service().clear(memory.memory_ctx(bot))
    return []


Cleanup.add_sweeper("ws", sweep)
