"""Knowledge-file MCP tool handlers."""

from __future__ import annotations

import asyncio

from bisheng.bootstrap.open_api_knowledge import mark_existing_upload, max_file_id, reject_name_conflict
from bisheng.open_endpoints.domain.schemas.filelib import OpenFileMove, OpenSpaceFileTags
from bisheng.open_mcp import application
from bisheng.open_mcp.compatibility import map_file_list_to_mcp, map_file_record_to_mcp
from bisheng.open_mcp.contracts import (
    FileMoveData,
    FolderCreateData,
    FolderCreateInput,
    KnowledgeFileDeleteInput,
    KnowledgeFileListInput,
    KnowledgeFileRenameData,
    KnowledgeFileRenameInput,
    KnowledgeFilesDeleteInput,
    KnowledgeFileUploadInput,
    OpenRecycleIds,
    OpenRecycleTrash,
    OperationResult,
    RecycleListData,
    RecycleListInput,
    RecycleMutationData,
    SpaceFileTagsData,
    SpaceTagCreateInput,
    SpaceTagData,
    SpaceTagListData,
    SpaceTagListInput,
    UploadTokenData,
    UploadTokenInput,
)
from bisheng.open_mcp.upload import prepared_upload
from bisheng.utils import calc_data_sha256


def _file_sha256(path: str) -> str:
    with open(path, "rb") as staged:
        return calc_data_sha256(staged)


async def knowledge_file_upload(arguments: KnowledgeFileUploadInput):
    async with application.knowledge_repositories() as repos:
        request = application.current_request()
        await application.ensure_upload_allowed(
            request=request,
            command=arguments,
            version_repo=repos.version,
            doc_repo=repos.document,
            file_repo=repos.file,
        )
        if arguments.confirmation_token:
            from bisheng.open_api.domain.services.upload_confirmation import resolve_confirmation

            owner = await application._recycle_owner(request, arguments.knowledge_id, repos)
            return map_file_record_to_mcp(await resolve_confirmation(owner, arguments))
        async with prepared_upload(arguments) as (path, file_name):
            # 权限预检通过、文件落盘之后再取：缩小并发上传把已存在文件误判为新文件的窗口
            max_id_before = await max_file_id()
            result = await application.upload_knowledge_file(
                request=request,
                command=arguments,
                path=path,
                file_name=file_name,
                version_repo=repos.version,
                doc_repo=repos.document,
                file_repo=repos.file,
            )
            record = map_file_record_to_mcp(result)
            if record.confirmation_token:
                return record
            content_hash = await asyncio.to_thread(_file_sha256, path)
            await reject_name_conflict(getattr(result, "id", None), max_id_before, content_hash)
    record.already_exists = mark_existing_upload({}, getattr(result, "id", None), max_id_before)["already_exists"]
    return record


async def knowledge_file_list(arguments: KnowledgeFileListInput):
    async with application.knowledge_repositories() as repos:
        result = await application.list_knowledge_files(
            request=application.current_request(),
            command=arguments,
            version_repo=repos.version,
            doc_repo=repos.document,
            file_repo=repos.file,
        )
    return map_file_list_to_mcp(result)


async def knowledge_file_delete(arguments: KnowledgeFileDeleteInput):
    await application.delete_knowledge_files(
        request=application.current_request(),
        file_ids=[arguments.file_id],
    )
    return OperationResult()


async def knowledge_files_delete(arguments: KnowledgeFilesDeleteInput):
    await application.delete_knowledge_files(
        request=application.current_request(),
        file_ids=arguments.file_ids,
    )
    return OperationResult()


async def knowledge_file_rename(arguments: KnowledgeFileRenameInput) -> KnowledgeFileRenameData:
    return await application.rename_space_resource(request=application.current_request(), command=arguments)


async def list_space_recycle(arguments: RecycleListInput):
    result = await application.list_space_recycle(request=application.current_request(), command=arguments)
    return RecycleListData.model_validate(result)


async def trash_space_items(arguments: OpenRecycleTrash):
    result = await application.mutate_space_recycle(
        request=application.current_request(),
        command=arguments,
        restore=False,
    )
    return RecycleMutationData.model_validate(result)


async def restore_space_items(arguments: OpenRecycleIds):
    result = await application.mutate_space_recycle(
        request=application.current_request(),
        command=arguments,
        restore=True,
    )
    return RecycleMutationData.model_validate(result)


async def create_folder(arguments: FolderCreateInput):
    return FolderCreateData.model_validate(
        await application.create_space_folder(request=application.current_request(), command=arguments)
    )


async def list_tags(arguments: SpaceTagListInput):
    return SpaceTagListData.model_validate(
        await application.list_space_tags(request=application.current_request(), command=arguments)
    )


async def create_tag(arguments: SpaceTagCreateInput):
    return SpaceTagData.model_validate(
        await application.create_space_tag(request=application.current_request(), command=arguments)
    )


async def set_file_tags(arguments: OpenSpaceFileTags):
    return SpaceFileTagsData.model_validate(
        await application.set_space_file_tags(request=application.current_request(), command=arguments)
    )


async def move_items(arguments: OpenFileMove):
    return FileMoveData.model_validate(
        await application.move_space_items(request=application.current_request(), command=arguments)
    )


async def issue_upload_token(arguments: UploadTokenInput):
    from bisheng.bootstrap.open_api_knowledge import issue_upload_token as _issue

    request = application.current_request()
    data = await _issue(
        request,
        knowledge_id=arguments.knowledge_id,
        parent_id=arguments.parent_id,
        file_size=arguments.file_size,
    )
    return UploadTokenData.model_validate({**data, "upload_origin": request.scope.get("managed_upload_origin")})


FILE_HANDLERS = {
    "bisheng_knowledge_file_rename": knowledge_file_rename,
    "bisheng_knowledge_file_upload": knowledge_file_upload,
    "bisheng_knowledge_file_list": knowledge_file_list,
    "bisheng_knowledge_file_delete": knowledge_file_delete,
    "bisheng_knowledge_files_delete": knowledge_files_delete,
    "bisheng_knowledge_recycle_list": list_space_recycle,
    "bisheng_knowledge_recycle_trash": trash_space_items,
    "bisheng_knowledge_recycle_restore": restore_space_items,
    "bisheng_knowledge_folder_create": create_folder,
    "bisheng_knowledge_tag_list": list_tags,
    "bisheng_knowledge_tag_create": create_tag,
    "bisheng_knowledge_file_tags_set": set_file_tags,
    "bisheng_knowledge_file_move": move_items,
    "bisheng_knowledge_upload_token": issue_upload_token,
}


__all__ = ["FILE_HANDLERS"]
