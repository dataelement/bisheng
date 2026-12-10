"""Dataset (KB-025) and annotation task (KB-026) create-and-list smoke checks.

KB-025 goes through the finetune dataset catalog that the platform 数据集 page uses; the
legacy /api/v1/dataset API has no caller. The annotation task service is synchronous, so it
runs in a thread. Annotation tasks have no name; the bot's own tasks are the self-check's
data (INV-1), and the app id is a ``selfcheck_`` marker because creating a task does not
validate apps.
"""

import asyncio
import io
import json

from bisheng.selfcheck.domain.checks.kb import _support as s
from bisheng.selfcheck.domain.registry import Outcome, check
from bisheng.selfcheck.domain.services.cleanup import PREFIX, Cleanup, Retained, is_run_name

MARK_KEPT = "标注任务的应用分配记录 (mark_app_user) 没有删除接口, 已随任务失效"


# One messages-format QA pair: the smallest text dataset the import validation accepts.
DATASET_JSONL = (
    json.dumps(
        {
            "messages": [
                {"role": "user", "content": "系统自检问题"},
                {"role": "assistant", "content": "系统自检答案"},
            ]
        },
        ensure_ascii=False,
    )
    + "\n"
).encode("utf-8")
DATASET_KEPT = "数据集删除是软删除, 上传的文件和预览包按产品逻辑留在对象存储"


async def _delete_dataset(bot, identifier: str) -> str:
    """DELETE /finetune/dataset-catalog/{identifier}."""
    from bisheng.finetune.domain.services.finetune_file import FinetuneFileService

    await FinetuneFileService.delete_preset_file(identifier, bot)
    return DATASET_KEPT


async def _list_datasets(keyword: str) -> list:
    """GET /finetune/dataset-catalog?keyword=..., the list on the platform 数据集 page."""
    from bisheng.finetune.domain.services.datasets import DatasetService

    return (await DatasetService.list_catalog(keyword=keyword, page=1, limit=100))["data"]


async def sweep_datasets(bot) -> list[Retained]:
    for row in await _list_datasets(PREFIX):
        if row["user_id"] == str(bot.user_id) and is_run_name(row["name"]):
            await _delete_dataset(bot, row["id"])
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
    from fastapi import UploadFile

    from bisheng.finetune.domain.services.finetune_file import FinetuneFileService

    bot = ctx.bot
    await s.safe_sweep(sweep_datasets, bot)
    name = f"{ctx.prefix}_ds"
    # POST /finetune/dataset-catalog/files: the local-file import of the 数据集 page.
    upload = UploadFile(io.BytesIO(DATASET_JSONL), filename=f"{name}.jsonl", size=len(DATASET_JSONL))
    try:
        rows = await FinetuneFileService.upload_file([upload], False, bot, expected_type="text", name=name)
    finally:
        await upload.close()
    identifier = rows[0]["id"]

    async def remove() -> str:
        return await _delete_dataset(bot, identifier)

    ctx.register_cleanup("dataset", name, remove)
    listed = next((row for row in await _list_datasets(name) if row["id"] == identifier), None)
    if listed is None:
        return Outcome("fail", "数据集导入后在数据集列表里查不到")
    report = listed.get("dataset_report") or {}
    if not report.get("validated") or report.get("samples") != 1:
        return Outcome(
            "fail", f"数据集导入后校验结果不对: 校验通过={report.get('validated')}, 样本数={report.get('samples')}"
        )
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
