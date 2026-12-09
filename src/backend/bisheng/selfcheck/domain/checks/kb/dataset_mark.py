"""Dataset (KB-025) and annotation task (KB-026) create-and-list smoke checks.

Both services are synchronous, so they run in a thread. Annotation tasks have no name; the
bot's own tasks are the self-check's data (INV-1), and the app id is a ``selfcheck_`` marker
because creating a task does not validate apps.
"""

import asyncio

from bisheng.selfcheck.domain.checks.kb import _support as s
from bisheng.selfcheck.domain.registry import Outcome, check
from bisheng.selfcheck.domain.services.cleanup import PREFIX, Cleanup, Retained

MARK_KEPT = "标注任务的应用分配记录 (mark_app_user) 没有删除接口, 已随任务失效"


def _delete_dataset(bot, dataset_id: int) -> None:
    from bisheng.api.services.dataset_service import DatasetService

    DatasetService.delete_dataset(dataset_id, bot)


def _list_datasets(keyword: str) -> list:
    from bisheng.api.services.dataset_service import DatasetService

    rows, _ = DatasetService.build_dataset_list(1, 100, keyword)
    return rows


async def sweep_datasets(bot) -> list[Retained]:
    for row in await asyncio.to_thread(_list_datasets, PREFIX):
        if s.field(row, "user_id") == bot.user_id and s.field(row, "name").startswith(PREFIX):
            await asyncio.to_thread(_delete_dataset, bot, s.field(row, "id"))
    return []


def _delete_mark_task(task_id: int) -> None:
    from bisheng.database.models.mark_record import MarkRecordDao
    from bisheng.database.models.mark_task import MarkTaskDao

    MarkTaskDao.delete_task(task_id)
    MarkRecordDao.del_record(task_id)


def _list_mark_tasks(bot) -> list:
    from bisheng.database.models.mark_task import MarkTaskDao

    rows, _ = MarkTaskDao.get_task_list(0, bot.user_id, None, 100, 1)
    return rows


async def sweep_mark_tasks(bot) -> list[Retained]:
    for task in await asyncio.to_thread(_list_mark_tasks, bot):
        if task.create_id == bot.user_id:
            await asyncio.to_thread(_delete_mark_task, task.id)
    return []


@check("KB-025", "smoke", timeout=30)
async def dataset_create_and_list(ctx):
    from bisheng.api.services.dataset_service import DatasetService
    from bisheng.api.v1.schema.dataset_param import CreateDatasetParam

    bot = ctx.bot
    await s.safe_sweep(sweep_datasets, bot)
    name = f"{ctx.prefix}_ds"
    dataset = await asyncio.to_thread(
        DatasetService.create_dataset,
        bot.user_id,
        CreateDatasetParam(name=name, description="系统自检临时数据", file_url=None, qa_list=None),
    )

    async def remove():
        await asyncio.to_thread(_delete_dataset, bot, dataset.id)

    ctx.register_cleanup("dataset", name, remove)
    if not any(s.field(row, "id") == dataset.id for row in await asyncio.to_thread(_list_datasets, name)):
        return Outcome("fail", "数据集创建后在列表里查不到")
    return None


@check("KB-026", "smoke", timeout=30)
async def mark_task_create_and_list(ctx):
    from bisheng.database.models.mark_task import MarkTask, MarkTaskDao

    bot = ctx.bot
    await s.safe_sweep(sweep_mark_tasks, bot)
    app_id = f"{ctx.prefix}_app"
    # Same rows as POST /mark/create_task; the DAO returns the task the endpoint discards.
    task = await asyncio.to_thread(
        MarkTaskDao.create_task_with_assignments,
        MarkTask(create_id=bot.user_id, create_user=bot.user_name, app_id=app_id, process_users=str(bot.user_id)),
        [app_id],
        [bot.user_id],
    )
    task_id = task.id

    async def remove() -> str:
        await asyncio.to_thread(_delete_mark_task, task_id)
        return MARK_KEPT

    ctx.register_cleanup("mark_task", str(task_id), remove)
    if not any(row.id == task_id for row in await asyncio.to_thread(_list_mark_tasks, bot)):
        return Outcome("fail", "标注任务创建后在列表里查不到")
    return None


Cleanup.add_sweeper("dataset", s.sweeper(sweep_datasets))
Cleanup.add_sweeper("mark_task", s.sweeper(sweep_mark_tasks))
