from .base import BaseErrorCode


# Knowledge Space module error codes: 180xx
class SpaceNotFoundError(BaseErrorCode):
    Code: int = 18000
    Msg: str = "Knowledge Space does not exist"


class SpaceLimitError(BaseErrorCode):
    Code: int = 18001
    Msg: str = "You can create a maximum of 200 Knowledge Spaces"


class DepartmentKnowledgeSpaceExistsError(BaseErrorCode):
    Code: int = 18002
    Msg: str = "Department knowledge space already exists"


class SpaceNameDuplicateError(BaseErrorCode):
    Code: int = 18003
    Msg: str = "知识空间名称已存在"


class DepartmentKnowledgeSpaceAmbiguousError(BaseErrorCode):
    Code: int = 18004
    Msg: str = "部门存在多个可选知识库，请先明确目标知识库"


class PersonalDefaultSpaceCreationBusyError(BaseErrorCode):
    Code: int = 18005
    Msg: str = "个人知识库正在创建或创建服务暂不可用, 请稍后重试"


class SpaceNameAllocationBusyError(BaseErrorCode):
    Code: int = 18006
    Msg: str = "知识库名称正在分配或服务暂不可用, 请稍后重试"


class McpFolderRetrievalScopeLimitError(BaseErrorCode):
    Code: int = 18007
    Msg: str = "目录检索范围过大，请选择更小的目录或设置 recursive=false"


class SpaceFolderNotFoundError(BaseErrorCode):
    Code: int = 18010
    Msg: str = "Folder does not exist"


class SpaceFolderDepthError(BaseErrorCode):
    Code: int = 18011
    Msg: str = "Directory depth cannot exceed 10 levels"


class SpaceFolderDuplicateError(BaseErrorCode):
    Code: int = 18012
    Msg: str = "Folder name already exists in this directory"


class SpaceFolderCircularMoveError(BaseErrorCode):
    Code: int = 18013
    Msg: str = "Cannot move a folder into itself or its own subdirectory"


class SpaceFileNotFoundError(BaseErrorCode):
    Code: int = 18020
    Msg: str = "File does not exist"


class SpaceFileDuplicateError(BaseErrorCode):
    Code: int = 18021
    Msg: str = "A file with the same name or content already exists in this space"


class SpaceFileExtensionError(BaseErrorCode):
    Code: int = 18022
    Msg: str = "File extension cannot be changed during rename"


class SpaceFileNameDuplicateError(BaseErrorCode):
    Code: int = 18023
    Msg: str = "File name already exists in this space"


class SpaceFileSizeLimitError(BaseErrorCode):
    Code: int = 18024
    Msg: str = "File size limit exceeded"


class SpaceFileEncodingDuplicateError(BaseErrorCode):
    Code: int = 18025
    Msg: str = "文件编码已存在"


class SpaceBusinessDomainCodeInvalidError(BaseErrorCode):
    Code: int = 18026
    Msg: str = "Invalid business domain code"


# ── Subscribe ────────────────────────────────────────────────────────────────


class SpaceSubscribePrivateError(BaseErrorCode):
    Code: int = 18030
    Msg: str = "Private knowledge spaces cannot be subscribed to"


class SpaceAlreadySubscribedError(BaseErrorCode):
    Code: int = 18031
    Msg: str = "You have already subscribed to or applied for this knowledge space"


class SpaceSubscribeLimitError(BaseErrorCode):
    Code: int = 18032
    Msg: str = "You can subscribe to a maximum of 50 knowledge spaces"


# ── Permission ────────────────────────────────────────────────────────────────


class SpacePermissionDeniedError(BaseErrorCode):
    Code: int = 18040
    Msg: str = "Permission denied: only the creator or admin can perform this operation"


class SpaceInvalidLevelError(BaseErrorCode):
    Code: int = 18041
    Msg: str = "Invalid knowledge space level"


class SpaceInvalidScopeOwnerError(BaseErrorCode):
    Code: int = 18042
    Msg: str = "Invalid knowledge space owner"


class SpaceCreatePublicDeniedError(BaseErrorCode):
    Code: int = 18043
    Msg: str = "Only super admin can create public knowledge spaces"


class SpaceCreateDepartmentDeniedError(BaseErrorCode):
    Code: int = 18044
    Msg: str = "Only super admin can create department knowledge spaces"


class SpaceCreateTeamDeniedError(BaseErrorCode):
    Code: int = 18045
    Msg: str = "You can only create team knowledge spaces for your user groups"


class SpaceAuthorizeSubjectDeniedError(BaseErrorCode):
    Code: int = 18046
    Msg: str = "This subject type cannot be authorized for the knowledge space level"


class SpaceAuthorizeScopeDeniedError(BaseErrorCode):
    Code: int = 18047
    Msg: str = "The authorization target is outside the allowed knowledge space scope"


class SpaceTenantMismatchError(BaseErrorCode):
    Code: int = 18048
    Msg: str = "当前租户与知识空间归属租户不一致，暂不支持该操作，请切换到知识空间所属租户后重试"


# —— TAG
class SpaceTagExistsError(BaseErrorCode):
    Code: int = 18050
    Msg: str = "Tag already exists in this space"


class ReviewTagFeatureDisabledError(BaseErrorCode):
    Code: int = 18051
    Msg: str = "待审核标签功能已关闭，无法提交 AI 标签或人工标签"


# —— Version management
class VersionManagementDisabledError(BaseErrorCode):
    Code: int = 18060
    Msg: str = "Version management is disabled."


class VersionLinkFileNotReadyError(BaseErrorCode):
    Code: int = 18061
    Msg: str = "File must finish parsing before version management."


class VersionLinkTargetUnavailableError(BaseErrorCode):
    Code: int = 18062
    Msg: str = "Target document is unavailable."


class VersionLinkSourceMultiVersionError(BaseErrorCode):
    Code: int = 18063
    Msg: str = "Source document already has multiple versions and cannot be linked to another document."


class VersionLinkSourceFileMissingError(BaseErrorCode):
    Code: int = 18064
    Msg: str = "Source file no longer exists or has been deleted."


# F027: cursor-based pagination — cursor parsing/version/context/key-length failed
class KnowledgeSpaceInvalidCursorError(BaseErrorCode):
    Code: int = 18070
    Msg: str = "Invalid pagination cursor"


class FavoriteSpaceProtectedError(BaseErrorCode):
    Code: int = 18071
    Msg: str = "『我的收藏』为系统知识库，不可删除或修改"


class SpaceNameSensitiveWordError(BaseErrorCode):
    Code: int = 18072
    Msg: str = "名称包含敏感词，请修改后重试"


class SpaceFileNameSensitiveWordError(BaseErrorCode):
    Code: int = 18073
    Msg: str = "文件名包含敏感词，请修改后重试"


class SpaceFileContentSensitiveWordError(BaseErrorCode):
    Code: int = 18074
    Msg: str = "文件内容包含敏感词，请修改后重试"


class SpacePersonalCreateForbiddenError(BaseErrorCode):
    Code: int = 18075
    Msg: str = "个人知识库不支持手动新建"


class PersonalSpaceProtectedError(BaseErrorCode):
    Code: int = 18076
    Msg: str = "个人知识库不支持删除或授权"


class KnowledgeSpaceTagLibraryNotBoundError(BaseErrorCode):
    Code: int = 18077
    Msg: str = "请先为知识库绑定标签库后再添加标签"


class SpacePersonalPinForbiddenError(BaseErrorCode):
    Code: int = 18078
    Msg: str = "个人知识库不支持置顶"


class SpacePinLimitError(BaseErrorCode):
    Code: int = 18079
    Msg: str = "每类最多置顶 5 个知识库"


class SpaceNamePendingApprovalError(BaseErrorCode):
    Code: int = 18091
    Msg: str = "该知识库名称正在审核中"


# —— Free space deletion / migration to department knowledge space
class FreeSpaceMigrationTargetNotFoundError(BaseErrorCode):
    Code: int = 18081
    Msg: str = "无法迁移：创建者无主部门，或所属部门（含上级）未绑定科室知识库"


class FreeSpaceMigrationEmbeddingMismatchError(BaseErrorCode):
    Code: int = 18082
    Msg: str = "无法迁移：源库与目标科室库的向量模型不一致"


class FreeSpaceMigratingError(BaseErrorCode):
    Code: int = 18083
    Msg: str = "该知识库正在迁移中，请稍后再试"


class PortalHotSearchDisabledError(BaseErrorCode):
    Code: int = 18084
    Msg: str = "门户热搜批处理已关闭"


class PortalPdfArtifactUnavailableError(BaseErrorCode):
    Code: int = 18085
    Msg: str = "PDF 生成失败, 请稍后重试"


class PortalPdfDownloadBusyError(BaseErrorCode):
    Code: int = 18086
    Msg: str = "下载任务繁忙, 请稍后重试"


class PortalPdfDownloadTimeoutError(BaseErrorCode):
    Code: int = 18087
    Msg: str = "PDF 生成超时, 请稍后重试"


class PortalShareDownloadGrantInvalidError(BaseErrorCode):
    Code: int = 18088
    Msg: str = "分享下载授权已失效"


class PortalPdfDownloadGenerationError(BaseErrorCode):
    Code: int = 18089
    Msg: str = "PDF 生成失败, 请稍后重试"


class PortalPdfDownloadServiceUnavailableError(BaseErrorCode):
    Code: int = 18090
    Msg: str = "下载服务暂不可用"


class FolderOrBatchDownloadNotAllowedError(BaseErrorCode):
    Code: int = 18092
    Msg: str = "不支持文件夹或批量下载"


class DailyDownloadLimitExceededError(BaseErrorCode):
    Code: int = 18093
    Msg: str = "已达当日下载次数上限"


# —— Canonical document distribution
class KnowledgeDocumentEntryConflictError(BaseErrorCode):
    Code: int = 18094
    Msg: str = "同一文档在目标知识库中已存在入口，或文档无法安全合并"


class KnowledgeDocumentEntryTypeInvalidError(BaseErrorCode):
    Code: int = 18095
    Msg: str = "当前入口类型不允许执行该操作"


class KnowledgeDocumentManagerRequiredError(BaseErrorCode):
    Code: int = 18096
    Msg: str = "只有当前管理入口可以修改文档内容"


class KnowledgeDocumentDownloadDeniedError(BaseErrorCode):
    Code: int = 18097
    Msg: str = "当前分享策略或本地权限不允许下载"


class KnowledgeDocumentStateConflictError(BaseErrorCode):
    Code: int = 18098
    Msg: str = "文档状态已变化或容器中存在分发文件，请刷新后重试"


class KnowledgeDocumentActiveShareError(BaseErrorCode):
    Code: int = 18099
    Msg: str = "文档仍存在有效分享，请先撤回分享"


class KnowledgeViolationDeleteForbiddenError(BaseErrorCode):
    """无权违规删除, 或从个人库发起, 或功能关闭."""

    Code: int = 18052
    Msg: str = "无权对这份文档做违规删除"


class KnowledgeViolationDocumentIdentityMissingError(BaseErrorCode):
    """文件没有知识文档身份, 无法确认全部副本."""

    Code: int = 18053
    Msg: str = "无法确认这份文档的全部副本"


class KnowledgeViolationDocumentBusyError(BaseErrorCode):
    """发布或分享还在准备中, 整单拒绝."""

    Code: int = 18054
    Msg: str = "文档正在发布或分享, 请稍后重试"


class AbnormalFileStateConflictError(BaseErrorCode):
    """异常上传处理时, 文件已不再处于可处理的失败状态."""

    Code: int = 18055
    Msg: str = "文件已不在异常状态"


class AbnormalUploadRetryFailedError(BaseErrorCode):
    """重新解析任务没有入队, 文件状态已回到原来的异常状态."""

    Code: int = 18056
    Msg: str = "重新解析失败"


class KnowledgeFileViolationRetryForbiddenError(BaseErrorCode):
    """内容违规文件不可重新解析, 需要重新上传合规文档."""

    Code: int = 18057
    Msg: str = "内容违规文件不可重新解析，请上传合规文档"


class KnowledgeFileStaleMembershipRetryForbiddenError(BaseErrorCode):
    """旧归属不能覆盖已写入的新归属, 不可对同一条记录重新解析."""

    Code: int = 18058
    Msg: str = "文件归属已经更新，不能再用旧版本重新解析。请删除后重新上传。"


class KnowledgeFileTerminalRetryForbiddenError(BaseErrorCode):
    """Encrypted, damaged, unsupported, or textless files cannot be reparsed."""

    Code: int = 18059
    Msg: str = "该文件不能重新解析，请上传合规文档"


class PortalManualRecommendationInvalidError(BaseErrorCode):
    Code: int = 18080
    Msg: str = "人工推荐知识无效，请检查知识库范围、文件状态及归属"


class UploadBatchKeyRejectedError(BaseErrorCode):
    Code: int = 18007
    Msg: str = "上传批次键不能用于当前用户或当前知识库"
