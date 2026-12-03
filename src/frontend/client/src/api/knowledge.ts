import request, { formatApiErrorMessage } from "./request";
import { resolveDepartmentDisplayName } from "~/utils/departmentDisplayName";

function logKnowledgeMutationStart(action: string, details: Record<string, unknown>): number {
    const startedAt = Date.now();
    console.info(`[knowledge:${action}] start`, details);
    return startedAt;
}

function logKnowledgeMutationSuccess(action: string, details: Record<string, unknown>, startedAt: number): void {
    console.info(`[knowledge:${action}] success`, {
        ...details,
        duration_ms: Date.now() - startedAt,
    });
}

function logKnowledgeMutationError(
    action: string,
    details: Record<string, unknown>,
    startedAt: number,
    error: unknown
): void {
    console.error(`[knowledge:${action}] failed`, {
        ...details,
        duration_ms: Date.now() - startedAt,
        error,
    });
}

async function withKnowledgeMutationLog<T>(
    action: string,
    details: Record<string, unknown>,
    task: () => Promise<T>
): Promise<T> {
    const startedAt = logKnowledgeMutationStart(action, details);
    try {
        const result = await task();
        logKnowledgeMutationSuccess(action, details, startedAt);
        return result;
    } catch (error) {
        logKnowledgeMutationError(action, details, startedAt, error);
        throw error;
    }
}

// Standard backend response wrapper
interface ApiResponse<T> {
    status_code: number;
    status_message: string;
    data: T;
}

// ─────────────────────────────────────────────
// Enums (kept aligned with backend value strings)
// ─────────────────────────────────────────────

/** File processing status */
export enum FileStatus {
    UPLOADING = "uploading",
    PROCESSING = "processing",
    SUCCESS = "success",
    FAILED = "failed",
    REBUILDING = "rebuilding",
    WAITING = "waiting",
    TIMEOUT = "timeout",
    VIOLATION = "violation"
}

/** File / folder type used for UI rendering */
export enum FileType {
    FOLDER = "folder",
    PDF = "pdf",
    DOC = "doc",
    DOCX = "docx",
    XLS = "xls",
    XLSX = "xlsx",
    PPT = "ppt",
    PPTX = "pptx",
    JPG = "jpg",
    JPEG = "jpeg",
    PNG = "png",
    HTML = "html",
    TXT = "txt",
    MD = "md",
    AUDIO = "audio",
    VIDEO = "video",
    WEB = "web",
    WPS = "wps",
    DPS = "dps",
    ET = "et",
    OTHER = "other"
}

/** Space visibility / auth type */
export enum VisibilityType {
    PUBLIC = "public",
    PRIVATE = "private",
    APPROVAL = "approval"
}

/** Sort field */
export enum SortType {
    NAME = "file_name",
    TYPE = "file_type",
    SIZE = "file_size",
    UPDATE_TIME = "update_time"
}

/** Sort values accepted by space list APIs (mine/joined/managed) */
export enum SpaceSortType {
    NAME = "name",
    UPDATE_TIME = "update_time",
    /** Admin-defined manual order; spaces never dragged fall back to recency. */
    SORT_WEIGHT = "sort_weight"
}

/** Sort direction */
export enum SortDirection {
    ASC = "asc",
    DESC = "desc"
}

/** User role within a space */
export enum SpaceRole {
    CREATOR = "creator",
    ADMIN = "admin",
    MEMBER = "member"
}

export enum SpaceLevel {
    PUBLIC = "public",
    DEPARTMENT = "department",
    TEAM = "team",
    TEAM_KS = "team_ks",
    PERSONAL = "personal",
}

export type SpaceOwnerType =
    | "tenant_root_department"
    | "department"
    | "user_group"
    | "user";

// ─────────────────────────────────────────────
// Frontend domain interfaces (used by components)
// ─────────────────────────────────────────────

/** Knowledge space model used throughout the UI */
export interface KnowledgeSpace {
    id: string;
    name: string;
    description?: string;
    icon?: string;
    visibility: VisibilityType;   // mapped from auth_type
    creator: string;              // mapped from user_name
    creatorId: string;            // mapped from user_id
    memberCount?: number;         // mapped from member_count
    fileCount?: number;           // success-indexed file count
    totalFileCount?: number;
    role: SpaceRole;
    isPinned: boolean;
    createdAt: string;            // mapped from create_time
    updatedAt: string;            // mapped from update_time
    tags: string[];
    isReleased: boolean;          // mapped from is_released
    autoTagEnabled?: boolean;
    autoTagLibraryId?: number | null;
    autoTagLibraryIds?: number[];
    /** "library" when bound to a tenant tag library, "custom" when backed by per-space tags */
    autoTagMode?: "library" | "custom";
    /** Populated only when autoTagMode === "custom" */
    autoTagCustomTags?: string[] | null;

    // Used only by the "square explore" UI
    isFollowed?: boolean;
    isPending?: boolean;
    // join | joined | pending | rejected (square list & preview)
    squareStatus?: "join" | "joined" | "pending" | "rejected";

    /** Optional subscription status (e.g. "subscribed") from detail APIs */
    subscriptionStatus?: string;
    /** 当前用户是否可以退出该知识空间 */
    canUnsubscribe?: boolean;

    /** "department" when bound to a department, "normal" otherwise */
    spaceKind?: "normal" | "department";
    /** True when the space is a clinic space (team-level space bound to a department) */
    isClinic?: boolean;
    departmentId?: number;
    departmentName?: string;
    departmentShortName?: string;
    departmentDisplayName?: string;
    approvalEnabled?: boolean;
    sensitiveCheckEnabled?: boolean;
    spaceLevel: SpaceLevel;
    ownerType?: SpaceOwnerType;
    ownerId?: number;
    ownerName?: string;
    ownerDisplayName?: string;
    /** 当前用户是否已收藏该空间（mapped from is_favorite） */
    isFavorite: boolean;
    /** Portal business-domain codes bound to this knowledge space */
    businessDomainCodes?: string[];
    /** Whether this configurable space participates in portal knowledge discovery */
    portalDiscoveryEnabled?: boolean;
    /** 当前用户能否拖拽这一条库 (服务端矩阵, 与 sort 写接口一致) */
    canReorder?: boolean;
}

export interface KnowledgeSpaceCreateOptions {
    canCreatePublic: boolean;
    canCreateDepartment: boolean;
    canCreateTeam: boolean;
    canCreatePersonal: boolean;
    departments: KnowledgeSpaceCreateOptionDepartment[];
    userGroups: Array<{ id: number; groupName: string }>;
    defaultSpaceLevel: SpaceLevel;
}

export interface KnowledgeSpaceCreateOptionDepartment {
    id: number;
    name: string;
    shortName?: string;
    displayName: string;
    pathName?: string;
    displayPathName?: string;
}

export interface KnowledgeSpaceCreateDepartmentNode {
    id: number;
    dept_id: string;
    name: string;
    short_name?: string | null;
    display_name?: string;
    parent_id: number | null;
    member_count?: number;
    org_level?: string | null;
    children?: KnowledgeSpaceCreateDepartmentNode[];
}

export interface KnowledgeSpaceCreateMyDepartmentTreeResponse {
    data: KnowledgeSpaceCreateDepartmentNode[];
    bound_department_ids: number[];
}

export interface KnowledgeSpaceCreateOptionUserGroup {
    id: number;
    groupName: string;
}

export interface KnowledgeSpaceCreateOptionPage<T> {
    data: T[];
    total: number;
}

export interface GroupedKnowledgeSpaces {
    publicSpaces: KnowledgeSpace[];
    departmentSpaces: KnowledgeSpace[];
    teamSpaces: KnowledgeSpace[];
    personalSpaces: KnowledgeSpace[];
}

export interface WorkflowKnowledgeBase {
    id: string;
    name: string;
}

export interface WorkflowKnowledgeFile {
    id: string;
    name: string;
    status?: number | string;
    fileType?: number | string;
    fileLevelPath?: string;
}

export type SpaceSubscribeStatus = "subscribed" | "pending";

export interface SubscribeSpaceResult {
    status: SpaceSubscribeStatus;
    spaceId: string;
}

/** Space tag entity used by tagging UI */
export interface SpaceTag {
    id: number;
    name: string;
    resource_type?: string;
    /** tag_library tags come from bound libraries; knowledge_space tags are space-native. */
    business_type?: string;
    /** Present on pending review tags returned by the space tag API. */
    review_status?: number;
    /** Populated by tag lookup when the tag belongs to a tag library. */
    tag_library_id?: number;
    tag_library_name?: string;
    /** Whether tag_library_id is bound to the current knowledge space (lookup only). */
    is_bound_to_space?: boolean;
}

export function isPendingReviewSpaceTag(tag: Pick<SpaceTag, "review_status">): boolean {
    return tag.review_status === 0;
}

export function isUnboundLibraryLookupTag(
    tag: Pick<SpaceTag, "tag_library_id" | "is_bound_to_space">,
): boolean {
    return tag.tag_library_id != null && tag.is_bound_to_space === false;
}

export function isLibrarySpaceTag(tag: SpaceTag): boolean {
    return tag.business_type === "tag_library";
}

export interface SpaceTagLibraryGroup {
    libraryId: number | null;
    libraryName: string;
    tags: SpaceTag[];
}

const UNGROUPED_SPACE_TAG_LIBRARY_KEY = "__ungrouped__";

export function getSpaceTagLibraryGroupKey(tag: SpaceTag): string {
    if (tag.tag_library_id != null) {
        return `lib:${tag.tag_library_id}`;
    }
    const libraryName = (tag.tag_library_name || "").trim();
    if (libraryName) {
        return `name:${libraryName}`;
    }
    return UNGROUPED_SPACE_TAG_LIBRARY_KEY;
}

/** Group space tags by tag library for display (e.g. search dropdown). */
export function groupSpaceTagsByLibrary(tags: SpaceTag[]): SpaceTagLibraryGroup[] {
    const groupMap = new Map<string, SpaceTagLibraryGroup>();

    for (const tag of tags) {
        const key = getSpaceTagLibraryGroupKey(tag);
        let group = groupMap.get(key);
        if (!group) {
            group = {
                libraryId: tag.tag_library_id ?? null,
                libraryName: (tag.tag_library_name || "").trim(),
                tags: [],
            };
            groupMap.set(key, group);
        }
        group.tags.push(tag);
    }

    const groups = Array.from(groupMap.values());
    for (const group of groups) {
        group.tags.sort((a, b) => a.name.localeCompare(b.name));
    }
    groups.sort((a, b) => {
        const aUngrouped = getSpaceTagLibraryGroupKey(a.tags[0]) === UNGROUPED_SPACE_TAG_LIBRARY_KEY;
        const bUngrouped = getSpaceTagLibraryGroupKey(b.tags[0]) === UNGROUPED_SPACE_TAG_LIBRARY_KEY;
        if (aUngrouped !== bUngrouped) {
            return aUngrouped ? 1 : -1;
        }
        return a.libraryName.localeCompare(b.libraryName);
    });
    return groups;
}

export function isBoundLibraryTagName(
    tagName: string,
    recommendedTags: Array<Pick<KnowledgeSpaceTagLibraryTagItem, "name">> = [],
): boolean {
    const normalized = tagName.trim().toLowerCase();
    if (!normalized) return false;
    return recommendedTags.some((item) => item.name.trim().toLowerCase() === normalized);
}

export type SpaceTagAddHint = "under_review" | "exists_in_other_library";

/** Hint when user adds a pending-review tag. Unbound library tags are allowed. */
export function resolveSpaceTagAddHint(
    tag: SpaceTag,
    _recommendedTags: Array<Pick<KnowledgeSpaceTagLibraryTagItem, "name">> = [],
): SpaceTagAddHint | null {
    if (tag.review_status === 0) {
        return "under_review";
    }
    return null;
}

function parseBooleanConfigFlag(value: unknown): boolean | null {
    if (value === true || value === 1) return true;
    if (value === false || value === 0) return false;
    if (value === "true" || value === "1") return true;
    if (value === "false" || value === "0") return false;
    return null;
}

/** Extract review-tag visibility from API envelopes (supports nested workstation config). */
export function extractReviewTagVisibilityFlag(payload: unknown): boolean | null {
    if (payload == null) return null;
    if (typeof payload !== "object") {
        return parseBooleanConfigFlag(payload);
    }

    const record = payload as Record<string, unknown>;
    for (const key of ["enabled", "review_tag_visible", "reviewTagVisible", "visible"]) {
        const parsed = parseBooleanConfigFlag(record[key]);
        if (parsed !== null) return parsed;
    }

    for (const nestedKey of ["data", "config"]) {
        const nested = record[nestedKey];
        if (nested && typeof nested === "object") {
            const parsed = extractReviewTagVisibilityFlag(nested);
            if (parsed !== null) return parsed;
        }
    }

    return null;
}

export function countSpaceNativeTags(
    tags: SpaceTag[],
    recommendedTags: Array<Pick<KnowledgeSpaceTagLibraryTagItem, "name">> = [],
): number {
    return tags.filter(
        (tag) => !isLibrarySpaceTag(tag) && !isBoundLibraryTagName(tag.name, recommendedTags),
    ).length;
}

/** Whether a tag counts toward the 50-name limit (bound tag-library tags only). */
export function isBoundLibraryTagForLimit(
    tag: SpaceTag,
    recommendedTags: Array<Pick<KnowledgeSpaceTagLibraryTagItem, "name">> = [],
): boolean {
    if (isLibrarySpaceTag(tag)) return true;
    return isBoundLibraryTagName(tag.name, recommendedTags);
}

function isApprovedTagNameForLimit(tag: SpaceTag): boolean {
    if (tag.review_status === undefined || tag.review_status === null) {
        return true;
    }
    return tag.review_status === 1;
}

/** Count distinct approved bound tag-library tag names (pending review tags are excluded). */
export function countBoundLibraryTagNamesForLimit(
    tags: SpaceTag[],
    recommendedTags: Array<Pick<KnowledgeSpaceTagLibraryTagItem, "name">> = [],
): number {
    const names = new Set<string>();
    for (const tag of tags) {
        if (!isBoundLibraryTagForLimit(tag, recommendedTags)) continue;
        if (!isApprovedTagNameForLimit(tag)) continue;
        const name = tag.name.trim().toLowerCase();
        if (name) names.add(name);
    }
    return names.size;
}

/** Space member entity used by member-management dialog */
export interface SpaceMember {
    user_id: number;
    user_name: string;
    user_avatar?: string | null;
    role: "creator" | "admin" | "member";
    groups?: string[];
}

/** File or folder item returned from the space children API */
export interface FileTag {
    id: number;
    name: string;
    resource_type?: string;
    /** 0 = pending review; 1 = approved */
    review_status?: number;
    business_type?: string;
}

export function isPendingReviewTagStatus(reviewStatus?: number | null): boolean {
    return reviewStatus === 0;
}

export interface SensitiveWordHit {
    word: string;
    count: number;
}

export interface KnowledgeFileSensitiveCheck {
    autoReply?: string;
    hits: SensitiveWordHit[];
}

export type KnowledgeDocumentEntryType =
    | "normal"
    | "manager"
    | "publish"
    | "share";

export interface KnowledgeDocumentEntryCapabilities {
    canView: boolean;
    canPreview: boolean;
    canDownload: boolean;
    canMove: boolean;
    canManageMembers: boolean;
    canEditContent: boolean;
    canPublish: boolean;
    canShare: boolean;
    canDelete: boolean;
}

export interface KnowledgeFile {
    id: string;
    name: string;
    /** AI-generated rename suggestion; non-empty when the backend proposes a new file name. */
    aliasName?: string;
    type: FileType;
    size?: number;
    status?: FileStatus;
    tags: FileTag[];
    path: string;
    parentId?: string;           // mapped from parent_id
    spaceId: string;
    createdAt: string;           // mapped from create_time
    updatedAt: string;           // mapped from update_time
    thumbnail?: string;
    errorMessage?: string;
    sensitiveCheck?: KnowledgeFileSensitiveCheck;
    /** Number of successfully parsed files (folders only) */
    successFileNum?: number;
    /** Total number of files (folders only) */
    fileNum?: number;
    /** Number of visible successfully parsed files (folders only) */
    visibleSuccessFileNum?: number;
    /** Number of files in PROCESSING/WAITING/REBUILDING (folders only) */
    processingFileNum?: number;
    /** Source of the file, e.g. 'channel' for subscription channel files */
    fileSource?: string;
    userMetadata?: Record<string, any>;
    sourceUrl?: string;
    /** Path of the existing duplicate file (when status is DUPLICATE) */
    oldFileLevelPath?: string;
    approvalRequestId?: number;
    approvalStatus?: string;
    approvalReason?: string;
    fileEncoding?: string | null;        // mapped from file_encoding
    fileSubcategoryCode?: string | null; // mapped from file_subcategory_code
    businessDomainCode?: string | null; // mapped from business_domain_code (file-level selection)
    summary?: string;
    isPendingApproval?: boolean;
    /** True when the file has an active publish approval; UI locks every action except download. */
    hasPendingPublishApproval?: boolean;
    version_no?: number;          // primary version number; absent for folders / legacy files
    is_multi_version?: boolean;   // true when the document has >=2 versions
    has_similar?: boolean;        // true when similar_status === 1 (pending review)
    user_name?: string;           // mapped from user_name — original uploader of this file
    uploaderUserId?: number;      // mapped from user_id — 文档详情里的上传人
    updater_name?: string;        // mapped from updater_name — last updater of this file
    folderPath?: string;          // mapped from folder_path / file_level_path
    sourcePath?: string;          // mapped from source_path
    sourceSpaceId?: string;       // mapped from source_space_id for direct share origin
    sourceSpaceName?: string;     // mapped from source_space_name / knowledge_name / space_name
    sourceDepartmentName?: string; // mapped from source_department_name for direct share origin
    sourceDepartmentShortName?: string;
    sourceDepartmentDisplayName?: string;
    originalUploaderId?: number;
    originalUploaderName?: string;
    originalKnowledgeId?: number;
    originalKnowledgeName?: string;
    /** Department portal content decision. This never replaces backend authorization. */
    contentAccess?: "allowed" | "approval_required" | "unavailable" | string;
    /** Existing download_file decision, independent from department view approval. */
    canDownload?: boolean;
    /** Marks a file projected from a valid department knowledge space. */
    isDepartmentFile?: boolean;
    entryType?: KnowledgeDocumentEntryType;
    entryStatus?: string | null;
    distributionInvalidReason?: string | null;
    canonicalDocumentId?: number | null;
    canonicalVersionId?: number | null;
    managerFileId?: number | null;
    managerSpaceId?: number | null;
    projectionStatus?: string;
    projectionReady?: boolean;
    desiredContentGeneration?: number;
    appliedContentGeneration?: number;
    desiredEntryGeneration?: number;
    appliedEntryGeneration?: number;
    capabilities?: KnowledgeDocumentEntryCapabilities;
    // Transient UI-only fields
    isCreating?: boolean;
    /** 0–100 upload progress for in-flight uploads */
    uploadProgress?: number;
    /** Distinguishes byte upload vs backend registration for large files */
    uploadPhase?: "uploading" | "registering";
    /** Transient state while portal lazily loads folder statistics */
    folderStatsLoading?: boolean;
    /** Transient state when portal folder statistics failed to load */
    folderStatsError?: boolean;
}

export interface KnowledgeFolderStats {
    folderId: string;
    fileNum: number;
    successFileNum: number;
    visibleSuccessFileNum: number;
    processingFileNum: number;
}

export interface UploadedFileRecord extends KnowledgeFile {
    spaceName: string;
    spaceLevel?: SpaceLevel;
    folderPathName: string;
    businessDomainCodes?: string[];
}

export type KnowledgeParseQueuePositionState = "queued" | "processing" | "not_queued" | "unavailable";

export interface KnowledgeParseQueuePositionItem {
    fileId: number;
    state: KnowledgeParseQueuePositionState;
    aheadWaitingCount: number | null;
}

export interface KnowledgeParseQueuePositionsResponse {
    items: KnowledgeParseQueuePositionItem[];
    activeCount: number;
    waitingCount: number | null;
    approximate: true;
    asOf: string;
}

export interface UploadFolderRecommendationFileReq {
    client_file_id: string;
    file_name: string;
}

export interface UploadFolderRecommendationItem {
    clientFileId: string;
    fileName: string;
    recommendedFolderId: string | null;
    recommendedFolderName: string;
    recommendedFolderPath: string;
    reason: string;
}

// ─────────────────────────────────────────────
// Backend raw types (snake_case from API responses)
// ─────────────────────────────────────────────

interface RawKnowledgeSpace {
    id: number;
    name: string;
    description?: string;
    icon?: string;
    auth_type: string;           // "public" | "private"
    user_name?: string;
    user_id?: number;
    member_count?: number;
    file_count?: number;
    total_file_count?: number;
    follower_num?: number;
    file_num?: number;
    role?: string;
    user_role?: string;
    is_pinned?: boolean;
    create_time?: string;
    update_time?: string;
    tags?: string[];
    is_released?: boolean;
    auto_tag_enabled?: boolean;
    auto_tag_library_id?: number | null;
    auto_tag_library_ids?: number[];
    auto_tag_mode?: "library" | "custom";
    auto_tag_custom_tags?: string[] | null;
    is_pending?: boolean;
    is_followed?: boolean;
    subscription_status?: string;
    can_unsubscribe?: boolean;
    space_level?: string;
    owner_type?: string;
    owner_id?: number;
    owner_name?: string;
    owner_display_name?: string;
    business_domain_codes?: string[];
    is_clinic?: boolean;
    department_id?: number;
    department_name?: string;
    department_short_name?: string;
    department_display_name?: string;
    portal_discovery_enabled?: boolean | null;
    can_reorder?: boolean;
}

export interface KnowledgeSpaceTagLibraryListItem {
    id: number;
    name: string;
    description?: string | null;
    tag_count: number;
    is_builtin: boolean;
}

export interface KnowledgeSpaceTagLibraryTagItem {
    name: string;
    resource_type: string;
    resource_count?: number;
    create_time?: string | null;
    creator_name?: string | null;
    /** 0 = pending review */
    review_status?: number;
}

/** Tag-library manual_tag entries are displayed as system tags (matches Platform). */
export function normalizeTagLibraryResourceType(resourceType: string): string {
    const normalized = String(resourceType || "").trim();
    if (normalized === "ai_auto_tag" || normalized === "system_tag" || normalized === "manual_tag") {
        return normalized;
    }
    return normalized || "manual_tag";
}

export interface KnowledgeSpaceTagLibraryPage {
    data: KnowledgeSpaceTagLibraryListItem[];
    total: number;
}

export interface UploadFileRegistrationMetadata {
    file_category_code?: string;
    file_subcategory_code?: string;
    business_domain_code?: string;
    manual_tag_ids?: number[];
    manual_tag_names?: string[];
    upload_batch_key?: string;
}

interface RawSpaceChild {
    id: number;
    name: string;
    /** "folder" | "file" */
    type: string;
    /** For files: "pdf" | "docx" | etc. */
    file_type?: string;
    size?: number;
    status?: string | number;
    tags?: string[];
    path?: string;
    parent_id?: number;
    space_id?: number;
    create_time?: string;
    update_time?: string;
    thumbnail?: string;
    error_message?: string;
    remark?: string;
    file_source?: string;
    user_metadata?: Record<string, any>;
    approval_request_id?: number;
    approval_status?: string;
    approval_reason?: string;
    is_pending_approval?: boolean;
    has_pending_publish_approval?: boolean;
    file_encoding?: string | null;
    abstract?: string | null;
    summary?: string | null;
}

/** Raw file record returned by addFiles / knowledge file APIs */
interface RawKnowledgeFile {
    id: number;
    knowledge_id: number;
    file_name: string;
    /** Numeric file type from backend (e.g. 1 = docx, etc.) */
    file_type: number;
    /** Numeric status: 1 = processing, 2 = failed, 3 = success */
    status: number;
    file_size?: number;
    object_name?: string;
    file_path?: string;
    file_level_path?: string;
    level?: number;
    user_name?: string;
    user_id?: number;
    create_time?: string;
    update_time?: string;
    remark?: string;
    thumbnails?: string | null;
    success_file_num?: number;
    file_num?: number;
    visible_success_file_num?: number;
    processing_file_num?: number;
    tags?: Array<{ id: number; name: string }>;
}

/** Upload API response */
export interface UploadFileResponse {
    file_name: string;
    file_path: string;
    flowId: string | null;
    relative_path: string | null;
    repeat: boolean;
    repeat_file_name: string | null;
    repeat_update_time: string | null;
}

// ─────────────────────────────────────────────
// Mapper functions (backend → frontend)
// ─────────────────────────────────────────────

/** Map a raw backend space to the frontend KnowledgeSpace model */
export function mapSpace(raw: RawKnowledgeSpace): KnowledgeSpace {
    return {
        id: String(raw.id),
        name: raw.name,
        description: raw.description,
        icon: raw.icon,
        visibility: (raw.auth_type as VisibilityType) || VisibilityType.PRIVATE,
        creator: raw.user_name || "",
        creatorId: String(raw.user_id ?? ""),
        // 列表接口可能提供统计；详情接口不提供时保留 undefined，避免误显示为 0。
        memberCount: raw.member_count ?? raw.follower_num,
        fileCount: raw.file_count ?? raw.file_num,
        totalFileCount: raw.total_file_count ?? raw.file_num ?? raw.file_count,
        role: (raw.user_role as SpaceRole) || (raw.role as SpaceRole) || SpaceRole.MEMBER,
        isPinned: raw.is_pinned ?? false,
        createdAt: raw.create_time || "",
        updatedAt: raw.update_time || "",
        tags: Array.isArray(raw.tags) ? raw.tags : [],
        isReleased: raw.is_released ?? false,
        autoTagEnabled: raw.auto_tag_enabled ?? false,
        autoTagLibraryIds: Array.isArray(raw.auto_tag_library_ids) && raw.auto_tag_library_ids.length
            ? raw.auto_tag_library_ids.map(Number)
            : raw.auto_tag_library_id
                ? [Number(raw.auto_tag_library_id)]
                : [],
        autoTagLibraryId: raw.auto_tag_library_id ?? (raw.auto_tag_library_ids?.[0] ?? null),
        autoTagMode: raw.auto_tag_mode ?? (raw.auto_tag_custom_tags ? "custom" : "library"),
        autoTagCustomTags: Array.isArray(raw.auto_tag_custom_tags)
            ? raw.auto_tag_custom_tags
            : null,
        isPending: raw.is_pending ?? false,
        isFollowed: raw.is_followed ?? false,
        // Some detail endpoints may carry subscription_status; keep it if present.
        subscriptionStatus:
            (raw as any).subscription_status ??
            (raw as any).subscriptionStatus ??
            undefined,
        canUnsubscribe: Boolean((raw as any).can_unsubscribe ?? (raw as any).canUnsubscribe ?? false),
        spaceKind: (raw as any).space_kind || "normal",
        isClinic: Boolean((raw as any).is_clinic),
        departmentId: (raw as any).department_id ?? undefined,
        departmentName: (raw as any).department_name ?? undefined,
        departmentShortName: (raw as any).department_short_name ?? undefined,
        departmentDisplayName: resolveDepartmentDisplayName({
            displayName: (raw as any).department_display_name,
            shortName: (raw as any).department_short_name,
            name: (raw as any).department_name,
        }) || undefined,
        approvalEnabled:
            (raw as any).approval_enabled !== undefined
                ? Boolean((raw as any).approval_enabled)
                : undefined,
        sensitiveCheckEnabled:
            (raw as any).sensitive_check_enabled !== undefined
                ? Boolean((raw as any).sensitive_check_enabled)
                : undefined,
        spaceLevel: ((raw as any).space_level as SpaceLevel) || SpaceLevel.PERSONAL,
        ownerType: (raw as any).owner_type as SpaceOwnerType | undefined,
        ownerId: (raw as any).owner_id ?? undefined,
        ownerName: (raw as any).owner_name ?? undefined,
        ownerDisplayName: resolveDepartmentDisplayName({
            displayName: (raw as any).owner_display_name,
            name: (raw as any).owner_name,
        }) || undefined,
        isFavorite: (raw as any).is_favorite ?? false,
        businessDomainCodes: Array.isArray((raw as any).business_domain_codes)
            ? (raw as any).business_domain_codes
                .map((code: unknown) => String(code ?? "").trim().toUpperCase())
                .filter(Boolean)
            : [],
        portalDiscoveryEnabled:
            raw.portal_discovery_enabled === null || raw.portal_discovery_enabled === undefined
                ? undefined
                : Boolean(raw.portal_discovery_enabled),
        canReorder: Boolean((raw as any).can_reorder ?? (raw as any).canReorder ?? false),
    };
}

function asArray<T = any>(value: unknown): T[] {
    return Array.isArray(value) ? value as T[] : [];
}

function extractList<T = any>(value: unknown): T[] {
    const payload: any = value ?? {};
    if (Array.isArray(payload)) return payload as T[];
    return asArray<T>(payload?.data ?? payload?.list ?? payload?.records);
}

function extractKnowledgeSpaceList(response: unknown): RawKnowledgeSpace[] {
    const wrapper: any = response ?? {};
    const payload: any = wrapper?.data ?? wrapper;
    const candidates = [
        payload,
        payload?.data,
        payload?.list,
        payload?.records,
        wrapper?.list,
        wrapper?.records,
    ];

    for (const candidate of candidates) {
        if (Array.isArray(candidate)) {
            return candidate;
        }
    }

    return [];
}

/** Derive explicit FileType enum value from a raw child item */
function deriveFileType(raw: any): FileType {
    // Backend: file_type: 0(dir) | 1(file)
    if (raw?.type === "folder" || raw?.file_type === 0 || raw?.file_type === "0") return FileType.FOLDER;
    if (raw?.file_source === "web_link") return FileType.WEB;
    if (raw?.file_source === "audio_transcript") return FileType.AUDIO;
    if (raw?.file_source === "video_transcript") return FileType.VIDEO;

    const fileName = raw?.file_name ?? raw?.name ?? raw?.object_name ?? raw?.path ?? "";
    const ext = String(fileName).split(".").pop()?.toLowerCase() ?? "";
    switch (ext) {
        case "pdf":
            return FileType.PDF;
        case "doc":
            return FileType.DOC;
        case "docx":
            return FileType.DOCX;
        case "xls":
            return FileType.XLS;
        case "xlsx":
            return FileType.XLSX;
        case "ppt":
            return FileType.PPT;
        case "pptx":
            return FileType.PPTX;
        case "jpg":
            return FileType.JPG;
        case "jpeg":
            return FileType.JPEG;
        case "png":
            return FileType.PNG;
        case "html":
            return FileType.HTML;
        case "htm":
            return FileType.HTML;
        case "txt":
            return FileType.TXT;
        case "md":
            return FileType.MD;
        case "mp3":
        case "wav":
        case "m4a":
        case "aac":
        case "flac":
        case "ogg":
            return FileType.AUDIO;
        case "mp4":
        case "mov":
        case "avi":
        case "mkv":
        case "webm":
            return FileType.VIDEO;
        case "wps":
            return FileType.WPS;
        case "dps":
            return FileType.DPS;
        case "et":
            return FileType.ET;
        default:
            return FileType.OTHER;
    }
}

function formatSensitiveViolationMessage(hits: any[]): string {
    const words = hits
        .map((item) => String(item?.word ?? "").trim())
        .filter(Boolean)
        .filter((word, index, arr) => arr.indexOf(word) === index);

    if (!words.length) {
        return "您上传的文件包含违规内容，请修改后重试";
    }

    return `您上传的文件包含违规内容：{${words.join(",")}}，请修改后重试`;
}

export function extractKnowledgeFileError(raw: any): string | undefined {
    const directMessage = raw?.error_message;
    if (typeof directMessage === "string" && directMessage.trim()) {
        return directMessage.trim();
    }

    const remark = raw?.remark;
    if (typeof remark !== "string" || !remark.trim()) {
        return undefined;
    }

    const trimmedRemark = remark.trim();
    try {
        const parsed = JSON.parse(trimmedRemark);
        if (parsed?.reason === "sensitive_check") {
            return formatSensitiveViolationMessage(Array.isArray(parsed?.hits) ? parsed.hits : []);
        }

        const statusMessage = parsed?.status_message;
        if (typeof statusMessage === "string" && statusMessage.trim()) {
            const replacedMessage = statusMessage.replace(/\{([^{}]+)\}/g, (placeholder, key) => {
                const value = parsed?.data?.data?.[key];
                if (value === undefined || value === null) {
                    return placeholder;
                }
                return String(value);
            }).trim();

            if (replacedMessage && replacedMessage !== statusMessage.trim()) {
                return replacedMessage;
            }
        }

        const nestedMessage =
            parsed?.data?.exception ??
            parsed?.exception ??
            parsed?.message;

        if (typeof nestedMessage === "string" && nestedMessage.trim()) {
            return nestedMessage.trim();
        }

        if (typeof statusMessage === "string" && statusMessage.trim()) {
            return statusMessage.trim();
        }

        if (typeof parsed?.old_name === "string" || typeof parsed?.new_name === "string") {
            return undefined;
        }
    } catch {
        return trimmedRemark;
    }

    return undefined;
}

export function extractKnowledgeFileSensitiveCheck(raw: any): KnowledgeFileSensitiveCheck | undefined {
    const remark = raw?.remark;
    if (typeof remark !== "string" || !remark.trim()) {
        return undefined;
    }
    try {
        const parsed = JSON.parse(remark.trim());
        if (parsed?.reason !== "sensitive_check") {
            return undefined;
        }
        const hits = Array.isArray(parsed?.hits)
            ? parsed.hits
                .map((item: any) => ({
                    word: String(item?.word ?? ""),
                    count: Number(item?.count ?? 0),
                }))
                .filter((item: SensitiveWordHit) => item.word && item.count > 0)
            : [];
        return {
            autoReply: typeof parsed?.auto_reply === "string" ? parsed.auto_reply : undefined,
            hits,
        };
    } catch {
        return undefined;
    }
}

/** Display title for imported web links — align with Platform (file_name stem). */
export function resolveWebLinkDisplayName(
    fileName: string,
    userMetadata?: Record<string, unknown>,
): string {
    const stem = fileName.replace(/\.md$/i, "").trim();
    if (stem) return stem;
    const webTitle = typeof userMetadata?.web_title === "string" ? userMetadata.web_title.trim() : "";
    return webTitle || "web-link";
}

/** Normalize user-entered web link display name to persisted file_name. */
export function toWebLinkFileName(displayName: string): string {
    const trimmed = displayName.trim();
    if (!trimmed) return trimmed;
    return trimmed.toLowerCase().endsWith(".md") ? trimmed : `${trimmed}.md`;
}

export function isWebLinkKnowledgeFile(file: Pick<KnowledgeFile, "fileSource" | "type">): boolean {
    return file.fileSource === "web_link" || file.type === FileType.WEB;
}

/** Map a raw space child (file/folder) to the frontend KnowledgeFile model */
export function mapChild(raw: any, spaceId: string): KnowledgeFile {
    // Backend keys in children response usually look like:
    // id, file_name, file_type(0|1), file_level_path, knowledge_id,
    // status(numeric), update_time/create_time, tags(list of {id,name}) for files
    const idVal = raw?.id ?? raw?.file_id ?? raw?.knowledge_file_id ?? "";
    const rawName = raw?.name ?? raw?.file_name ?? raw?.object_name ?? raw?.file_name ?? raw?.path ?? "";
    const userMetadata = raw?.user_metadata ?? raw?.userMetadata ?? {};
    const nameVal = raw?.file_source === "web_link"
        ? resolveWebLinkDisplayName(String(rawName), userMetadata)
        : rawName;

    const tags: FileTag[] = Array.isArray(raw?.tags)
        ? raw.tags
            .map((t: any) => {
                if (typeof t === "string") return { id: -1, name: t as string };
                const id = t?.id !== undefined && t?.id !== null ? Number(t.id) : -1;
                const name = t?.name !== undefined && t?.name !== null ? String(t.name) : "";
                const resource_type =
                    t?.resource_type !== undefined && t?.resource_type !== null
                        ? String(t.resource_type)
                        : undefined;
                const review_status =
                    t?.review_status !== undefined && t?.review_status !== null
                        ? Number(t.review_status)
                        : undefined;
                if (!name) return null;
                return { id, name, resource_type, review_status };
            })
            .filter((v: FileTag | null): v is FileTag => v !== null)
        : [];

    const statusVal = raw?.status;
    const status: FileStatus | undefined =
        typeof statusVal === "number"
            ? mapFileStatus(statusVal)
            : typeof statusVal === "string" && statusVal
                // Backend may return uppercase string like "FAILED" — normalize to lowercase enum value
                ? statusVal.toLowerCase() as FileStatus
                : undefined;
    const rawCapabilities = raw?.capabilities;
    const capabilities: KnowledgeDocumentEntryCapabilities | undefined =
        rawCapabilities && typeof rawCapabilities === "object"
            ? {
                canView: Boolean(rawCapabilities.can_view),
                canPreview: Boolean(rawCapabilities.can_preview),
                canDownload: Boolean(rawCapabilities.can_download),
                canMove: Boolean(rawCapabilities.can_move),
                canManageMembers: Boolean(rawCapabilities.can_manage_members),
                canEditContent: Boolean(rawCapabilities.can_edit_content),
                canPublish: Boolean(rawCapabilities.can_publish),
                canShare: Boolean(rawCapabilities.can_share),
                canDelete: Boolean(rawCapabilities.can_delete),
            }
            : undefined;

    return {
        id: idVal !== undefined && idVal !== null ? String(idVal) : "",
        name: String(nameVal),
        aliasName: raw?.alias_name ?? undefined,
        type: deriveFileType(raw),
        size: raw?.size ?? raw?.file_size,
        status,
        tags,
        path: raw?.path ?? raw?.file_level_path ?? String(nameVal),
        parentId: raw?.parent_id !== undefined && raw?.parent_id !== null ? String(raw.parent_id) : undefined,
        spaceId: String(raw?.space_id ?? raw?.knowledge_id ?? spaceId),
        createdAt: raw?.create_time ?? "",
        updatedAt: raw?.update_time ?? "",
        thumbnail: raw?.thumbnail ?? raw?.thumbnails,
        errorMessage: extractKnowledgeFileError(raw),
        sensitiveCheck: extractKnowledgeFileSensitiveCheck(raw),
        successFileNum: raw?.success_file_num !== undefined ? Number(raw.success_file_num) : undefined,
        fileNum: raw?.file_num !== undefined ? Number(raw.file_num) : undefined,
        visibleSuccessFileNum: raw?.visible_success_file_num !== undefined ? Number(raw.visible_success_file_num) : undefined,
        processingFileNum: raw?.processing_file_num !== undefined ? Number(raw.processing_file_num) : undefined,
        fileSource: raw?.file_source,
        userMetadata,
        sourceUrl: userMetadata?.final_url ?? userMetadata?.source_url,
        oldFileLevelPath: raw?.old_file_level_path,
        approvalRequestId: raw?.approval_request_id !== undefined ? Number(raw.approval_request_id) : undefined,
        approvalStatus: raw?.approval_status ?? undefined,
        approvalReason: raw?.approval_reason ?? undefined,
        isPendingApproval: Boolean(raw?.is_pending_approval),
        hasPendingPublishApproval: Boolean(raw?.has_pending_publish_approval),
        fileEncoding: raw?.file_encoding ?? null,
        fileSubcategoryCode: raw?.file_subcategory_code ?? null,
        businessDomainCode: raw?.business_domain_code ?? null,
        summary: raw?.summary ?? raw?.abstract ?? "",
        version_no: raw?.version_no !== undefined && raw?.version_no !== null ? Number(raw.version_no) : undefined,
        is_multi_version: Boolean(raw?.is_multi_version),
        has_similar: Boolean(raw?.has_similar),
        user_name: raw?.user_name ?? undefined,
        uploaderUserId: raw?.user_id != null ? Number(raw.user_id) : undefined,
        updater_name: raw?.updater_name ?? undefined,
        folderPath: raw?.folder_path ?? raw?.file_level_path ?? undefined,
        sourcePath: raw?.source_path ?? undefined,
        sourceSpaceId: raw?.source_space_id !== undefined && raw?.source_space_id !== null
            ? String(raw.source_space_id)
            : undefined,
        sourceSpaceName: raw?.source_space_name ?? raw?.knowledge_name ?? raw?.space_name ?? undefined,
        sourceDepartmentName: raw?.source_department_name ?? undefined,
        sourceDepartmentShortName: raw?.source_department_short_name ?? undefined,
        sourceDepartmentDisplayName: resolveDepartmentDisplayName({
            displayName: raw?.source_department_display_name,
            shortName: raw?.source_department_short_name,
            name: raw?.source_department_name,
        }) || undefined,
        originalUploaderId: raw?.original_uploader_id !== undefined && raw?.original_uploader_id !== null
            ? Number(raw.original_uploader_id)
            : undefined,
        originalUploaderName: raw?.original_uploader_name ?? undefined,
        originalKnowledgeId: raw?.original_knowledge_id !== undefined && raw?.original_knowledge_id !== null
            ? Number(raw.original_knowledge_id)
            : undefined,
        originalKnowledgeName: raw?.original_knowledge_name ?? undefined,
        contentAccess: raw?.content_access ?? undefined,
        canDownload: raw?.can_download !== undefined ? Boolean(raw.can_download) : undefined,
        isDepartmentFile: raw?.is_department_file !== undefined
            ? Boolean(raw.is_department_file)
            : undefined,
        entryType: raw?.entry_type ?? undefined,
        entryStatus: raw?.entry_status ?? undefined,
        distributionInvalidReason: raw?.distribution_invalid_reason ?? undefined,
        canonicalDocumentId: raw?.canonical_document_id ?? undefined,
        canonicalVersionId: raw?.canonical_version_id ?? undefined,
        managerFileId: capabilities?.canEditContent
            ? raw?.manager_file_id ?? undefined
            : undefined,
        managerSpaceId: raw?.manager_space_id ?? undefined,
        projectionStatus: raw?.projection_status ?? undefined,
        projectionReady: raw?.projection_ready !== undefined
            ? Boolean(raw.projection_ready)
            : undefined,
        desiredContentGeneration: raw?.desired_content_generation !== undefined
            ? Number(raw.desired_content_generation)
            : undefined,
        appliedContentGeneration: raw?.applied_content_generation !== undefined
            ? Number(raw.applied_content_generation)
            : undefined,
        desiredEntryGeneration: raw?.desired_entry_generation !== undefined
            ? Number(raw.desired_entry_generation)
            : undefined,
        appliedEntryGeneration: raw?.applied_entry_generation !== undefined
            ? Number(raw.applied_entry_generation)
            : undefined,
        capabilities,
    };
}

/** Derive FileType from file extension in file_name */
function deriveFileTypeFromName(fileName: string): FileType {
    const ext = fileName.split('.').pop()?.toLowerCase() || "";
    switch (ext) {
        case "pdf": return FileType.PDF;
        case "doc": return FileType.DOC;
        case "docx": return FileType.DOCX;
        case "xls": return FileType.XLS;
        case "xlsx": return FileType.XLSX;
        case "ppt": return FileType.PPT;
        case "pptx": return FileType.PPTX;
        case "jpg": return FileType.JPG;
        case "jpeg": return FileType.JPEG;
        case "png": return FileType.PNG;
        case "mp3":
        case "wav":
        case "m4a":
        case "aac":
        case "flac":
        case "ogg":
            return FileType.AUDIO;
        case "mp4":
        case "mov":
        case "avi":
        case "mkv":
        case "webm":
            return FileType.VIDEO;
        case "wps": return FileType.WPS;
        case "dps": return FileType.DPS;
        case "et": return FileType.ET;
        default: return FileType.OTHER;
    }
}

/** Map numeric status to FileStatus enum */
function mapFileStatus(status: number): FileStatus {
    switch (status) {
        case 1: return FileStatus.PROCESSING;
        case 2: return FileStatus.SUCCESS;
        case 3: return FileStatus.FAILED;
        case 4: return FileStatus.REBUILDING;
        case 5: return FileStatus.WAITING;
        case 6: return FileStatus.TIMEOUT;
        case 7: return FileStatus.VIOLATION;
        default: return FileStatus.WAITING;
    }
}

/** Convert FileStatus enum to backend numeric value */
export function fileStatusToNumber(status: FileStatus): number {
    switch (status) {
        case FileStatus.PROCESSING: return 1;
        case FileStatus.SUCCESS: return 2;
        case FileStatus.FAILED: return 3;
        case FileStatus.REBUILDING: return 4;
        case FileStatus.WAITING: return 5;
        case FileStatus.TIMEOUT: return 6;
        case FileStatus.VIOLATION: return 7;
        default: return 0;
    }
}

/** Backend `/children` filter: SUCCESS (2) only. Used for 广场预览 when user is not an active space member. */
export const SPACE_CHILDREN_STATUS_SUCCESS_ONLY: number[] = [2];

/** Map a raw knowledge file record to the frontend KnowledgeFile model */
function mapRawFile(raw: RawKnowledgeFile): KnowledgeFile {
    const isFolder = raw.file_type === 0;
    return {
        id: String(raw.id),
        name: raw.file_name,
        type: isFolder ? FileType.FOLDER : deriveFileTypeFromName(raw.file_name),
        size: raw.file_size,
        status: isFolder ? undefined : mapFileStatus(raw.status),
        tags: isFolder ? [] : asArray<FileTag>(raw.tags),
        path: raw.object_name || raw.file_name,
        parentId: undefined,
        spaceId: String(raw.knowledge_id),
        createdAt: raw.create_time || "",
        updatedAt: raw.update_time || "",
        thumbnail: raw.thumbnails || undefined,
        errorMessage: extractKnowledgeFileError(raw),
        sensitiveCheck: extractKnowledgeFileSensitiveCheck(raw),
        successFileNum: raw.success_file_num,
        fileNum: raw.file_num,
        visibleSuccessFileNum: raw.visible_success_file_num,
        processingFileNum: raw.processing_file_num,
    };
}

// ─────────────────────────────────────────────
// API functions — Space management
// ─────────────────────────────────────────────

/**
 * Get spaces created by the current user
 */
export async function getMineSpacesApi(params?: {
    order_by?: string;
}): Promise<KnowledgeSpace[]> {
    const res = await request.get<ApiResponse<RawKnowledgeSpace[]>>(`/api/v1/knowledge/space/mine`, {
        params: {
            order_by: params?.order_by,
        },
    });
    return extractKnowledgeSpaceList(res).map(mapSpace);
}

/**
 * Get spaces joined by the current user
 */
export async function getJoinedSpacesApi(params?: {
    order_by?: string;
}): Promise<KnowledgeSpace[]> {
    const res = await request.get<ApiResponse<RawKnowledgeSpace[]>>(`/api/v1/knowledge/space/joined`, {
        params: {
            order_by: params?.order_by,
        },
    });
    return extractKnowledgeSpaceList(res).map(mapSpace);
}

/**
 * Get all managed spaces (mine + joined, merged by backend)
 */
export async function getManagedSpacesApi(params?: {
    order_by?: string;
}): Promise<KnowledgeSpace[]> {
    const res = await request.get<ApiResponse<RawKnowledgeSpace[]>>(`/api/v1/knowledge/space/managed`, {
        params: {
            order_by: params?.order_by ?? 'name',
        },
    });
    return extractKnowledgeSpaceList(res).map(mapSpace);
}

/**
 * Get department knowledge spaces the current user belongs to
 */
export async function getDepartmentSpacesApi(params?: {
    order_by?: string;
}): Promise<KnowledgeSpace[]> {
    const res = await request.get<ApiResponse<RawKnowledgeSpace[]>>(`/api/v1/knowledge/space/department`, {
        params: {
            order_by: params?.order_by,
        },
    });
    return extractKnowledgeSpaceList(res).map(mapSpace);
}

export async function getSpacesByLevelApi(spaceLevel: SpaceLevel, params?: {
    order_by?: string;
}): Promise<KnowledgeSpace[]> {
    const res = await request.get<ApiResponse<RawKnowledgeSpace[]>>(`/api/v1/knowledge/space/level/${spaceLevel}`, {
        params: {
            order_by: params?.order_by,
        },
    });
    return extractKnowledgeSpaceList(res).map(mapSpace);
}

/**
 * Logged-in portal discovery includes public spaces and every valid department
 * space, independently from the caller's existing space membership.
 */
export async function getPortalDiscoverableSpacesApi(): Promise<KnowledgeSpace[]> {
    const res = await request.get<ApiResponse<{ spaces: RawKnowledgeSpace[] }>>(
        "/api/v1/knowledge/shougang-portal/spaces",
        {
            params: {
                discovery_scope: "public_and_department",
            },
        },
    );
    const payload: any = res?.data ?? res ?? {};
    return (Array.isArray(payload?.spaces) ? payload.spaces : []).map(mapSpace);
}

/**
 * Move a space between two neighbours in its reorder workset.
 * Pass the ids it was dropped between; either is null at the list edges.
 * Eligibility is decided by the server matrix, not a local admin-only gate.
 */
export async function reorderSpaceApi(
    spaceId: string,
    neighbours: { prev_space_id: string | null; next_space_id: string | null },
): Promise<void> {
    await request.post(`/api/v1/knowledge/space/${spaceId}/sort`, {
        prev_space_id: neighbours.prev_space_id ? Number(neighbours.prev_space_id) : null,
        next_space_id: neighbours.next_space_id ? Number(neighbours.next_space_id) : null,
    });
}

/**
 * Move a folder between two sibling folders in its directory order.
 * Pass the ids it was dropped between; either is null at the list edges.
 * Eligibility is the current parent directory can_manage, not a local admin-only gate.
 * Only folders participate in this ordering.
 */
export async function reorderFolderApi(
    spaceId: string,
    folderId: string,
    neighbours: { prev_folder_id: string | null; next_folder_id: string | null },
): Promise<void> {
    await request.post(`/api/v1/knowledge/space/${spaceId}/folders/${folderId}/sort`, {
        prev_folder_id: neighbours.prev_folder_id ? Number(neighbours.prev_folder_id) : null,
        next_folder_id: neighbours.next_folder_id ? Number(neighbours.next_folder_id) : null,
    });
}

export async function getGroupedSpacesApi(params?: {
    order_by?: string;
}): Promise<GroupedKnowledgeSpaces> {
    const res = await request.get<ApiResponse<any>>(`/api/v1/knowledge/space/grouped`, {
        params: {
            order_by: params?.order_by,
        },
    });
    const payload: any = res?.data ?? {};
    return {
        publicSpaces: asArray<RawKnowledgeSpace>(payload.public_spaces).map(mapSpace),
        departmentSpaces: asArray<RawKnowledgeSpace>(payload.department_spaces).map(mapSpace),
        teamSpaces: asArray<RawKnowledgeSpace>(payload.team_spaces).map(mapSpace),
        personalSpaces: asArray<RawKnowledgeSpace>(payload.personal_spaces).map(mapSpace),
    };
}

export async function getWorkflowKnowledgeBasesApi(params?: {
    keyword?: string;
    page_size?: number;
}): Promise<WorkflowKnowledgeBase[]> {
    const res = await request.get<ApiResponse<any>>(`/api/v1/knowledge`, {
        params: {
            permission_id: "use_kb",
            page_size: params?.page_size ?? 80,
            name: params?.keyword ?? "",
            type: 0,
        },
    });
    const payload: any = res?.data ?? res ?? {};
    return extractList<any>(payload).map((item) => ({
        id: String(item?.id ?? ""),
        name: String(item?.name ?? ""),
    })).filter((item) => item.id && item.name);
}

export async function getWorkflowKnowledgeFilesApi(params: {
    knowledge_id: string;
    page_size?: number;
}): Promise<WorkflowKnowledgeFile[]> {
    if (!params.knowledge_id) return [];
    const res = await request.get<ApiResponse<any>>(`/api/v1/knowledge/file_list/${params.knowledge_id}`, {
        params: {
            page_num: 1,
            page_size: params.page_size ?? 1000,
        },
        paramsSerializer: request.paramsSerializer,
    });
    const payload: any = res?.data ?? res ?? {};
    return extractList<any>(payload).map((item) => ({
        id: String(item?.id ?? ""),
        name: String(item?.file_name ?? item?.name ?? ""),
        status: item?.status,
        fileType: item?.file_type,
        fileLevelPath: item?.file_level_path ?? "",
    })).filter((item) => item.id && item.name);
}

export async function getCreateSpaceOptionsApi(): Promise<KnowledgeSpaceCreateOptions> {
    const res = await request.get<ApiResponse<any>>(`/api/v1/knowledge/space/create-options`);
    const raw: any = res?.data ?? {};
    return {
        canCreatePublic: Boolean(raw.can_create_public),
        canCreateDepartment: Boolean(raw.can_create_department),
        canCreateTeam: Boolean(raw.can_create_team),
        canCreatePersonal: raw.can_create_personal !== false,
        departments: asArray<any>(raw.departments).map((dept) => ({
            id: Number(dept.id),
            name: String(dept.name ?? ""),
            shortName: dept.short_name ?? undefined,
            displayName: resolveDepartmentDisplayName({
                displayName: dept.display_name,
                shortName: dept.short_name,
                name: dept.name,
            }),
            pathName: dept.path_name ?? undefined,
            displayPathName: dept.display_path_name ?? dept.path_name ?? undefined,
        })),
        userGroups: asArray<any>(raw.user_groups).map((group) => ({
            id: Number(group.id),
            groupName: String(group.group_name ?? ""),
        })),
        defaultSpaceLevel: (raw.default_space_level as SpaceLevel) || SpaceLevel.PERSONAL,
    };
}

export async function getCreateSpaceDepartmentsApi(params?: {
    keyword?: string;
    page?: number;
    pageSize?: number;
    approvalRequest?: boolean;
    signal?: AbortSignal;
}): Promise<KnowledgeSpaceCreateOptionPage<KnowledgeSpaceCreateDepartmentNode>> {
    const res = await request.get<ApiResponse<any>>(`/api/v1/knowledge/space/create-options/departments`, {
        params: {
            keyword: params?.keyword ?? "",
            page: params?.page ?? 1,
            page_size: params?.pageSize ?? 20,
            approval_request: params?.approvalRequest ? true : undefined,
        },
        signal: params?.signal,
    });
    const raw: any = res?.data ?? {};
    const rows = asArray<any>(raw.data);
    return {
        data: rows.map((dept) => mapCreateDepartmentNode(dept)),
        total: Number(raw.total ?? rows.length),
    };
}

export async function getCreateSpaceMyDepartmentTreeApi(params?: {
    excludeSpaceId?: string | number;
    signal?: AbortSignal;
}): Promise<KnowledgeSpaceCreateMyDepartmentTreeResponse> {
    const res = await request.get<ApiResponse<any>>(
        `/api/v1/knowledge/space/create-options/my-department-tree`,
        {
            params: {
                exclude_space_id: params?.excludeSpaceId ?? undefined,
            },
            signal: params?.signal,
        },
    );
    const raw: any = res?.data ?? {};
    return {
        data: asArray<any>(raw.data).map((dept) => mapCreateDepartmentNode(dept)),
        bound_department_ids: asArray<any>(raw.bound_department_ids)
            .map((id) => Number(id))
            .filter(Number.isFinite),
    };
}

function mapCreateDepartmentNode(raw: any): KnowledgeSpaceCreateDepartmentNode {
    return {
        id: Number(raw.id),
        dept_id: String(raw.dept_id ?? ""),
        name: String(raw.name ?? ""),
        short_name: raw.short_name ?? null,
        display_name: resolveDepartmentDisplayName({
            displayName: raw.display_name,
            shortName: raw.short_name,
            name: raw.name,
        }),
        parent_id: raw.parent_id == null ? null : Number(raw.parent_id),
        member_count: raw.member_count == null ? undefined : Number(raw.member_count),
        org_level: raw.org_level ? String(raw.org_level) : null,
        children: asArray<any>(raw.children).map((child) => mapCreateDepartmentNode(child)),
    };
}

export async function getCreateSpaceUserGroupsApi(params?: {
    keyword?: string;
    page?: number;
    pageSize?: number;
    signal?: AbortSignal;
}): Promise<KnowledgeSpaceCreateOptionPage<KnowledgeSpaceCreateOptionUserGroup>> {
    const res = await request.get<ApiResponse<any>>(`/api/v1/knowledge/space/create-options/user-groups`, {
        params: {
            keyword: params?.keyword ?? "",
            page: params?.page ?? 1,
            page_size: params?.pageSize ?? 20,
        },
        signal: params?.signal,
    });
    const raw: any = res?.data ?? {};
    const rows = asArray<any>(raw.data);
    return {
        data: rows.map((group) => ({
            id: Number(group.id),
            groupName: String(group.group_name ?? ""),
        })),
        total: Number(raw.total ?? rows.length),
    };
}

/**
 * Get public knowledge square (paginated)
 */
export async function getSquareSpacesApi(params?: {
    order_by?: string;
    sort_by?: string;
    page?: number;
    page_size?: number;
    keyword?: string;
}): Promise<{ data: KnowledgeSpace[]; total: number }> {
    const effectiveSort = params?.sort_by ?? params?.order_by;
    const res = await request.get<ApiResponse<any>>(`/api/v1/knowledge/space/square`, {
        params: {
            ...params,
            sort_by: effectiveSort,
        },
    });
    // Compatible response variants:
    // 1) { status_code, data: { total, page, page_size, data: [...] } }
    // 2) { status_code, data: [...] }
    // 3) { data: [...] }
    // 4) [...]
    const wrapper: any = res ?? {};
    const payload: any = wrapper?.data ?? wrapper ?? {};

    // Backend currently returns:
    // { total, page, page_size, data: [ { space: RawKnowledgeSpace, is_followed, is_pending }, ... ] }
    const rawList: any[] = Array.isArray(payload?.list)
        ? payload.list
        : Array.isArray(payload?.data)
            ? payload.data
            : Array.isArray(payload?.data?.data)
                ? payload.data.data
                : [];

    const mapped: KnowledgeSpace[] = rawList
        .map((item, index) => {
            const itemAny: any = item ?? {};
            const rawAny: any = itemAny?.space ?? itemAny;

            // Derive id/name defensively. Never use String(undefined) -> "undefined".
            const idVal =
                rawAny?.id ??
                rawAny?.space_id ??
                rawAny?.knowledge_space_id ??
                rawAny?.knowledgeSpaceId ??
                rawAny?.knowledge_id ??
                rawAny?.spaceId ??
                rawAny?.knowledgeId ??
                rawAny?.business_id ??
                rawAny?.businessId ??
                itemAny?.id ??
                itemAny?.space_id ??
                itemAny?.knowledge_id ??
                itemAny?.spaceId ??
                itemAny?.knowledgeId ??
                itemAny?.business_id ??
                itemAny?.businessId;

            const id = idVal !== undefined && idVal !== null ? String(idVal) : "";

            const nameVal =
                rawAny?.name ??
                rawAny?.space_name ??
                rawAny?.title ??
                itemAny?.name ??
                itemAny?.space_name ??
                itemAny?.title ??
                "";

            const descriptionVal =
                rawAny?.description ??
                rawAny?.desc ??
                itemAny?.description ??
                itemAny?.desc ??
                undefined;

            const creator =
                itemAny?.user_name ??
                rawAny?.user_name ??
                itemAny?.creator ??
                rawAny?.creator ??
                "";

            const creatorIdVal = rawAny?.user_id ?? itemAny?.user_id ?? rawAny?.userId ?? itemAny?.userId ?? "";

            const authTypeVal = rawAny?.auth_type ?? itemAny?.auth_type ?? rawAny?.authType ?? itemAny?.authType;
            const visibility = (authTypeVal as VisibilityType) || VisibilityType.PRIVATE;

            // status from subscription_status enum. Some square responses expose
            // only is_pending/is_followed, so keep those flags authoritative too.
            const subscriptionStatus = String(
                itemAny?.subscription_status ??
                rawAny?.subscription_status ??
                itemAny?.status ??
                rawAny?.status ??
                ""
            ).toLowerCase();
            const isReleased = Boolean(rawAny?.is_released ?? itemAny?.is_released);
            const isFollowed = Boolean(itemAny?.is_followed ?? rawAny?.is_followed) || subscriptionStatus === "subscribed";
            const isPending = Boolean(itemAny?.is_pending ?? rawAny?.is_pending) || subscriptionStatus === "pending";
            let squareStatus: "join" | "joined" | "pending" | "rejected" = "join";
            if (subscriptionStatus === "rejected") {
                squareStatus = "rejected";
            } else if (isFollowed) {
                squareStatus = "joined";
            } else if (isPending) {
                squareStatus = "pending";
            }

            const fileNum = itemAny?.file_num ?? rawAny?.file_num ?? rawAny?.fileNum ?? itemAny?.fileNum ?? 0;
            const followerNum =
                itemAny?.follower_num ?? rawAny?.follower_num ?? rawAny?.followerNum ?? itemAny?.followerNum ?? 0;

            const iconOrAvatar = itemAny?.avatar ?? rawAny?.avatar ?? rawAny?.icon ?? itemAny?.icon ?? "";
            const canUnsubscribe = Boolean(
                itemAny?.can_unsubscribe ??
                rawAny?.can_unsubscribe ??
                itemAny?.canUnsubscribe ??
                rawAny?.canUnsubscribe ??
                false
            );

            const createdAt = rawAny?.create_time ?? itemAny?.create_time ?? "";
            const updatedAt = rawAny?.update_time ?? itemAny?.update_time ?? "";

            const safeId = id || `${creatorIdVal || "space"}-${nameVal || "unknown"}-${index}`;

            return {
                id: safeId,
                name: String(nameVal ?? ""),
                description: descriptionVal !== undefined ? String(descriptionVal) : undefined,
                icon: iconOrAvatar,
                visibility,
                creator,
                creatorId: creatorIdVal !== undefined && creatorIdVal !== null ? String(creatorIdVal) : "",
                memberCount: Number(followerNum ?? 0),
                fileCount: Number(fileNum ?? 0),
                totalFileCount: Number(fileNum ?? 0),
                role: SpaceRole.MEMBER,
                isPinned: false,
                createdAt: createdAt ? String(createdAt) : "",
                updatedAt: updatedAt ? String(updatedAt) : "",
                tags: [],
                isReleased,
                isFollowed,
                isPending,
                squareStatus,
                subscriptionStatus: subscriptionStatus || undefined,
                canUnsubscribe,
                spaceLevel: (rawAny?.space_level as SpaceLevel) || SpaceLevel.PERSONAL,
                ownerType: rawAny?.owner_type as SpaceOwnerType | undefined,
                ownerId: rawAny?.owner_id ?? undefined,
                ownerName: rawAny?.owner_name ?? undefined,
            };
        })
        // Keep entries without id but avoid "undefined" key; drawer won't open for them.
        .map((s) => s);

    return {
        data: mapped,
        total: Number(payload?.total ?? payload?.data?.total ?? 0),
    };
}

/**
 * Create a new knowledge space
 */
export async function createSpaceApi(data: {
    name: string;
    description?: string;
    icon?: string;
    auth_type: string;
    is_released?: boolean;
    space_level?: SpaceLevel;
    department_id?: number;
    user_group_id?: number;
    is_clinic?: boolean;
    auto_tag_enabled?: boolean;
    auto_tag_library_id?: number | null;
    auto_tag_library_ids?: number[];
}): Promise<KnowledgeSpace> {
    const res: any = await request.post(`/api/v1/knowledge/space`, data);
    const statusCode = res?.status_code ?? res?.code ?? 200;
    if (statusCode !== 200) {
        throw new Error(formatApiErrorMessage(res) || "createSpaceApi failed");
    }
    const raw = res?.data;
    if (!raw || raw?.id === undefined || raw?.id === null) {
        throw new Error("createSpaceApi: missing data");
    }
    return mapSpace({ ...raw, user_role: SpaceRole.CREATOR });
}

/**
 * Update an existing knowledge space
 */
export async function updateSpaceApi(
    space_id: string,
    data: {
        name?: string;
        description?: string;
        icon?: string;
        auth_type?: string;
        is_released?: boolean;
        auto_tag_enabled?: boolean;
        auto_tag_library_id?: number | null;
        auto_tag_library_ids?: number[];
        department_id?: number;
        portal_discovery_enabled?: boolean;
    }
): Promise<KnowledgeSpace> {
    if (!space_id) throw new Error("space_id is required");
    const res = await request.put(`/api/v1/knowledge/space/${space_id}`, data) as ApiResponse<RawKnowledgeSpace>;
    return mapSpace(res.data);
}

export interface KnowledgeSpaceTagLibraryDetail extends KnowledgeSpaceTagLibraryListItem {
    tags: string[];
    tag_items?: KnowledgeSpaceTagLibraryTagItem[];
}

/** Collect unique tag names for preview chips (includes ai_auto_tag via tag_items). */
export function extractTagLibraryPreviewNames(
    detail: Pick<KnowledgeSpaceTagLibraryDetail, "tags" | "tag_items">,
): string[] {
    const seen = new Set<string>();
    const names: string[] = [];
    const items = detail.tag_items?.length
        ? detail.tag_items
        : (detail.tags ?? []).map((name) => ({ name }));
    for (const item of items) {
        const name = String(typeof item === "string" ? item : item.name ?? "").trim();
        if (!name || seen.has(name)) continue;
        seen.add(name);
        names.push(name);
    }
    return names;
}

/** Fetch a single tag library with its full tag list, used for the preview chips. */
export async function getKnowledgeSpaceTagLibraryDetailApi(
    library_id: number,
): Promise<KnowledgeSpaceTagLibraryDetail> {
    const res = await request.get<ApiResponse<KnowledgeSpaceTagLibraryDetail>>(
        `/api/v1/knowledge/space/tag-libraries/${library_id}`,
    );
    const payload: any = (res as any)?.data ?? res;
    const tagItems = Array.isArray(payload?.tag_items)
        ? payload.tag_items.map((item: any) => ({
            name: String(item?.name ?? ""),
            resource_type: normalizeTagLibraryResourceType(String(item?.resource_type ?? "manual_tag")),
            resource_count: item?.resource_count !== undefined ? Number(item.resource_count) : undefined,
            create_time: item?.create_time ?? null,
            creator_name: item?.creator_name ?? null,
        }))
        : [];
    return {
        id: Number(payload?.id),
        name: String(payload?.name ?? ""),
        description: payload?.description ?? null,
        tag_count: Number(payload?.tag_count ?? 0),
        is_builtin: Boolean(payload?.is_builtin),
        tags: Array.isArray(payload?.tags) ? payload.tags : [],
        tag_items: tagItems,
    };
}

/** List tag libraries bound to a knowledge space. */
export async function getKnowledgeSpaceTagLibrariesByKnowledgeApi(
    knowledge_id: string | number,
): Promise<KnowledgeSpaceTagLibraryListItem[]> {
    const res = await request.get<ApiResponse<KnowledgeSpaceTagLibraryListItem[]>>(
        `/api/v1/knowledge/space/tag-libraries/by-knowledge/${knowledge_id}`,
    );
    const payload: any = (res as any)?.data ?? res;
    return extractList<KnowledgeSpaceTagLibraryListItem>(payload).map((library) => ({
        ...library,
        id: Number(library.id),
    })).filter((library) => Number.isFinite(library.id) && library.id > 0);
}

/** Merge tag_items from all libraries bound to a knowledge space. */
export async function getBoundTagLibraryTagsForKnowledgeApi(
    knowledge_id: string | number,
): Promise<KnowledgeSpaceTagLibraryTagItem[]> {
    const libraries = await getKnowledgeSpaceTagLibrariesByKnowledgeApi(knowledge_id);
    if (!libraries.length) {
        return [];
    }
    const details = await Promise.all(
        libraries.map((library) =>
            getKnowledgeSpaceTagLibraryDetailApi(library.id).catch(() => null),
        ),
    );
    const seen = new Set<string>();
    const merged: KnowledgeSpaceTagLibraryTagItem[] = [];
    for (const detail of details) {
        const items = detail?.tag_items?.length
            ? detail.tag_items
            : (detail?.tags ?? []).map((name) => ({
                name,
                resource_type: "system_tag",
            }));
        for (const item of items) {
            const name = String(item.name ?? "").trim();
            if (!name) continue;
            const normalizedItem = {
                ...item,
                name,
                resource_type: normalizeTagLibraryResourceType(String(item.resource_type ?? "manual_tag")),
            };
            const key = `${normalizedItem.resource_type}:${name}`;
            if (seen.has(key)) continue;
            seen.add(key);
            merged.push(normalizedItem);
        }
    }
    return merged;
}

export async function getKnowledgeSpaceTagLibrariesApi(params?: {
    page?: number;
    page_size?: number;
    keyword?: string;
}): Promise<KnowledgeSpaceTagLibraryPage> {
    const res = await request.get<ApiResponse<KnowledgeSpaceTagLibraryPage>>(
        `/api/v1/knowledge/space/tag-libraries`,
        { params }
    );
    const payload: any = (res as any)?.data ?? res;
    return {
        data: Array.isArray(payload?.data) ? payload.data : [],
        total: Number(payload?.total ?? 0),
    };
}

/**
 * Whether the knowledge-space auto-tag UI is enabled for the current tenant.
 * Read-only; backed by the workstation knowledge-space config (with root→tenant
 * inheritance). Returns { visible: false } when not configured.
 */
export async function getKnowledgeSpaceAutoTagVisibilityApi(): Promise<{ visible: boolean }> {
    const res = await request.get<ApiResponse<{ visible: boolean }>>(
        `/api/v1/knowledge/space/auto-tag-visibility`
    );
    const payload: any = (res as any)?.data ?? res;
    return { visible: Boolean(payload?.visible) };
}

/**
 * Whether pending-review tag submission (AI / manual tags) is enabled for the current tenant.
 */
export async function getKnowledgeSpaceReviewTagVisibilityApi(): Promise<{ enabled: boolean }> {
    const readEnabled = (response: unknown): boolean | null => {
        const root: any = response ?? {};
        return (
            extractReviewTagVisibilityFlag(root?.data ?? root)
            ?? extractReviewTagVisibilityFlag(root)
        );
    };

    try {
        const res = await request.get<ApiResponse<{ enabled: boolean }>>(
            `/api/v1/knowledge/space/review-tag-visibility`
        );
        const enabled = readEnabled(res);
        if (enabled !== null) return { enabled };
    } catch {
        // fall through to workstation config
    }

    try {
        const res = await request.get(`/api/v1/workstation/config/knowledge_space`);
        const enabled = readEnabled(res);
        if (enabled !== null) return { enabled };
    } catch {
        // fall through
    }

    return { enabled: false };
}

/**
 * Get space detail info
 */
export async function getSpaceInfoApi(space_id: string): Promise<KnowledgeSpace> {
    if (!space_id) throw new Error("space_id is required");
    const res: any = await request.get<ApiResponse<RawKnowledgeSpace>>(
        `/api/v1/knowledge/space/${space_id}/info`
    );
    const statusCode = res?.status_code ?? res?.code;
    if (statusCode && statusCode !== 200) {
        throw new Error(res?.status_message || res?.message || "getSpaceInfoApi failed");
    }
    const raw = res?.data;
    if (!raw || raw?.id === undefined || raw?.id === null) {
        throw new Error("getSpaceInfoApi: missing data");
    }
    return mapSpace(raw);
}

/**
 * Get members of a space
 */
export async function getSpaceMembersApi(space_id: string): Promise<{ data: SpaceMember[]; total: number }> {
    const res: any = await request.get(`/api/v1/knowledge/space/${space_id}/members`);
    // Compatible response variants:
    // 1) { status_code, data: { data: [...], total } }
    // 2) { status_code, data: [...] }
    // 3) { data: [...] }
    // 4) [...]
    const wrapper = res ?? {};
    const payload = wrapper?.data ?? wrapper;
    const list = Array.isArray(payload)
        ? payload
        : Array.isArray(payload?.data)
            ? payload.data
            : Array.isArray(payload?.members)
                ? payload.members
                : [];

    const mapped: SpaceMember[] = list.map((m: any) => ({
        user_id: Number(m?.user_id ?? 0),
        user_name: String(m?.user_name ?? ""),
        user_avatar: m?.user_avatar ?? m?.avatar ?? null,
        role: String(m?.user_role ?? m?.role ?? "member") as SpaceMember["role"],
        groups: asArray(m?.user_groups ?? m?.groups)
            .map((g: any) => String(g?.name ?? g?.group_name ?? g))
            .filter(Boolean),
    }));

    return {
        data: mapped,
        total: Number(payload?.total ?? wrapper?.total ?? mapped.length ?? 0),
    };
}

/**
 * Update space member role
 * PUT /api/v1/knowledge/space/{space_id}/members/role
 */
export async function updateSpaceMemberRoleApi(space_id: string, body: {
    user_id: number;
    role: "admin" | "member";
}): Promise<void> {
    await request.put(`/api/v1/knowledge/space/${space_id}/members/role`, body);
}

/**
 * Delete space member
 * DELETE /api/v1/knowledge/space/{space_id}/members
 */
export async function removeSpaceMemberApi(space_id: string, user_id: number): Promise<void> {
    await request.deleteWithOptions(`/api/v1/knowledge/space/${space_id}/members`, {
        data: { user_id },
    });
}

/**
 * Get tags for a knowledge space.
 * Backend: GET /api/v1/knowledge/space/{space_id}/tag
 */
export async function getSpaceTagsApi(space_id: string): Promise<SpaceTag[]> {
    const res = await request.get<ApiResponse<SpaceTag[]>>(`/api/v1/knowledge/space/${space_id}/tag`);
    return extractList<SpaceTag>(res?.data);
}

/**
 * Lookup an existing tag by name without creating a review tag.
 * Backend: GET /api/v1/knowledge/space/{space_id}/tag/lookup
 */
export async function lookupSpaceTagApi(space_id: string, tag_name: string): Promise<SpaceTag | null> {
    const res = await request.get<ApiResponse<SpaceTag | null>>(
        `/api/v1/knowledge/space/${space_id}/tag/lookup`,
        { params: { tag_name } },
    );
    const raw = res?.data;
    if (!raw || raw.id === undefined || raw.id === null) {
        return null;
    }
    return raw as SpaceTag;
}

/**
 * Recommend up to 10 bound-library tags for a file.
 * Uses parse-time cache unless refresh is true.
 * Backend: POST /api/v1/knowledge/space/{space_id}/files/{file_id}/tag/recommend
 */
export async function recommendFileTagsApi(
    space_id: string,
    file_id: string,
    exclude_names: string[] = [],
    refresh = false,
): Promise<SpaceTag[]> {
    const res = await request.post<ApiResponse<SpaceTag[]>>(
        `/api/v1/knowledge/space/${space_id}/files/${file_id}/tag/recommend`,
        { exclude_names, refresh },
    );
    return extractList<SpaceTag>(res?.data);
}

/**
 * Add a new space tag.
 * Backend: POST /api/v1/knowledge/space/{space_id}/tag
 */
export async function addSpaceTagApi(space_id: string, tag_name: string): Promise<SpaceTag> {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const res = (await request.post(`/api/v1/knowledge/space/${space_id}/tag`, { tag_name })) as any;
    const statusCode = res?.status_code ?? res?.code ?? 200;
    if (statusCode !== 200) {
        const err: any = new Error(res?.status_message || "addSpaceTagApi failed");
        err.status_code = statusCode;
        err.status_message = res?.status_message;
        throw err;
    }
    const raw = res?.data;
    const tag = raw?.id !== undefined ? raw : raw?.data;
    if (!tag || tag.id === undefined || tag.id === null) {
        const err: any = new Error(res?.status_message || "addSpaceTagApi: missing tag id");
        err.status_code = statusCode;
        err.status_message = res?.status_message;
        throw err;
    }
    return tag as SpaceTag;
}

/**
 * Delete a space tag.
 * Backend: POST /api/v1/knowledge/space/{space_id}/tag/delete
 */
export async function deleteSpaceTagApi(space_id: string, tag_id: number): Promise<void> {
    return withKnowledgeMutationLog(
        "delete-space-tag",
        { method: "POST", space_id, tag_id },
        async () => {
            await request.post(`/api/v1/knowledge/space/${space_id}/tag/delete`, { tag_id });
        }
    );
}

/**
 * Overwrite tags for a single file.
 * Backend: POST /api/v1/knowledge/space/{space_id}/files/{file_id}/tag
 */
export async function updateFileTagsApi(
    space_id: string,
    file_id: string,
    tag_ids: number[],
    review_tag_ids?: number[],
): Promise<void> {
    return withKnowledgeMutationLog(
        "update-file-tags",
        { method: "POST", space_id, file_id, tag_ids, review_tag_ids },
        async () => {
            const payload: Record<string, number[]> = {
                tag_ids,
                review_tag_ids: review_tag_ids ?? [],
            };
            await request.post(`/api/v1/knowledge/space/${space_id}/files/${file_id}/tag`, payload);
        }
    );
}

/**
 * Batch add tags for files.
 * Backend: POST /api/v1/knowledge/space/{space_id}/files/batch-tag
 */
export async function batchUpdateTagsApi(
    space_id: string,
    data: { file_ids: number[]; tag_ids: number[]; review_tag_ids?: number[] }
): Promise<void> {
    return withKnowledgeMutationLog(
        "batch-update-tags",
        {
            method: "POST",
            space_id,
            file_ids: data.file_ids,
            tag_ids: data.tag_ids,
            review_tag_ids: data.review_tag_ids,
        },
        async () => {
            await request.post(`/api/v1/knowledge/space/${space_id}/files/batch-tag`, {
                file_ids: data.file_ids,
                tag_ids: data.tag_ids,
                review_tag_ids: data.review_tag_ids ?? [],
            });
        }
    );
}

/**
 * Batch overwrite tags for files — replaces each file's tag set instead of appending.
 * Backend: POST /api/v1/knowledge/space/{space_id}/files/batch-tag-overwrite
 */
export async function batchOverwriteTagsApi(
    space_id: string,
    data: { file_ids: number[]; tag_ids: number[]; review_tag_ids?: number[] }
): Promise<void> {
    return withKnowledgeMutationLog(
        "batch-overwrite-tags",
        {
            method: "POST",
            space_id,
            file_ids: data.file_ids,
            tag_ids: data.tag_ids,
            review_tag_ids: data.review_tag_ids,
        },
        async () => {
            await request.post(`/api/v1/knowledge/space/${space_id}/files/batch-tag-overwrite`, {
                file_ids: data.file_ids,
                tag_ids: data.tag_ids,
                review_tag_ids: data.review_tag_ids ?? [],
            });
        }
    );
}

/**
 * Batch update file classification (category / subcategory).
 * Backend: POST /api/v1/knowledge/space/{space_id}/files/batch-category
 */
export async function batchUpdateFileCategoryApi(
    space_id: string,
    data: { file_ids: number[]; file_category_code?: string | null; file_subcategory_code?: string | null }
): Promise<{ updated_file_ids: number[]; skipped: { file_id: number; reason: string }[] }> {
    return withKnowledgeMutationLog(
        "batch-update-file-category",
        { method: "POST", space_id, file_ids: data.file_ids },
        async () => {
            const res = await request.post(`/api/v1/knowledge/space/${space_id}/files/batch-category`, {
                file_ids: data.file_ids,
                file_category_code: data.file_category_code ?? null,
                file_subcategory_code: data.file_subcategory_code ?? null,
            }) as any;
            return res?.data ?? { updated_file_ids: [], skipped: [] };
        }
    );
}

/**
 * Batch update file business domain.
 * Backend: POST /api/v1/knowledge/space/{space_id}/files/batch-business-domain
 */
export async function batchUpdateFileBusinessDomainApi(
    space_id: string,
    data: { file_ids: number[]; business_domain_code: string }
): Promise<{ updated_file_ids: number[]; skipped: { file_id: number; reason: string }[] }> {
    return withKnowledgeMutationLog(
        "batch-update-file-business-domain",
        { method: "POST", space_id, file_ids: data.file_ids },
        async () => {
            const res = await request.post(`/api/v1/knowledge/space/${space_id}/files/batch-business-domain`, {
                file_ids: data.file_ids,
                business_domain_code: data.business_domain_code,
            }) as any;
            return res?.data ?? { updated_file_ids: [], skipped: [] };
        }
    );
}

/**
 * Subscribe to a space
 * POST /api/v1/knowledge/space/{space_id}/subscribe
 */
export async function subscribeSpaceApi(space_id: string): Promise<SubscribeSpaceResult> {
    const res = await request.post(`/api/v1/knowledge/space/${space_id}/subscribe`) as any;
    if (res?.status_code && res.status_code !== 200) {
        const msg =
            (res as any)?.status_message ||
            (res as any)?.message ||
            (res as any)?.msg ||
            "subscribe space failed";
        throw new Error(msg);
    }
    const payload = res?.data ?? res ?? {};
    const status = String(payload?.status ?? "").toLowerCase();
    if (status !== "subscribed" && status !== "pending") {
        throw new Error("subscribe space failed: missing subscription status");
    }
    return {
        status,
        spaceId: String(payload?.space_id ?? payload?.spaceId ?? space_id),
    };
}

/**
 * Unsubscribe from a space (leave)
 * POST /api/v1/knowledge/space/{space_id}/unsubscribe
 */
export async function unsubscribeSpaceApi(space_id: string): Promise<void> {
    await request.post(`/api/v1/knowledge/space/${space_id}/unsubscribe`);
}

/**
 * Delete a space
 * DELETE /api/v1/knowledge/space/{space_id}
 */
export async function deleteSpaceApi(space_id: string): Promise<void> {
    await request.delete(
        `/api/v1/knowledge/space/${space_id}`,
        // Opt into the interceptor's business-error pipeline: a blocked delete
        // (e.g. 权限不足 / 自由库迁移条件不满足) returns HTTP 200 with an envelope
        // status_code !== 200; without this it would resolve as a false success.
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        { skip403Redirect: true } as any,
    );
}

/**
 * Get the parent folder chain for a folder/file
 * GET /api/v1/knowledge/space/{space_id}/folders/{folder_id}/parent
 * Returns the ancestor path from root to the given folder
 */
export async function getFolderParentPathApi(
    spaceId: string,
    folderId: string
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
): Promise<Array<{ id: string; name: string }>> {
    const res = await request.get<ApiResponse<any>>(
        `/api/v1/knowledge/space/${spaceId}/folders/${folderId}/parent`
    );
    const data = res?.data;
    // Normalize: backend may return an array of objects with id/name or file_name
    return extractList(data).map((item: any) => ({
        id: String(item.id),
        name: item.name || item.file_name || String(item.id),
    }));
}

/**
 * What deleting a container would do to files published or shared elsewhere.
 *
 * Distribution entries never reach the recycle bin, so a container holding any
 * of them deletes irreversibly. Callers use this to say so before the user
 * commits.
 */
export interface DeleteImpactSummary {
    rollback_count: number;
    permanent_delete_count: number;
    soft_link_count: number;
    share_count: number;
    recyclable_count: number;
    irreversible: boolean;
    rollback_samples: Array<{ file_id: number; file_name: string }>;
}

const EMPTY_DELETE_IMPACT: DeleteImpactSummary = {
    rollback_count: 0,
    permanent_delete_count: 0,
    soft_link_count: 0,
    share_count: 0,
    recyclable_count: 0,
    irreversible: false,
    rollback_samples: [],
};

function normalizeDeleteImpact(data: unknown): DeleteImpactSummary {
    if (!data || typeof data !== "object") return EMPTY_DELETE_IMPACT;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const raw = data as any;
    return {
        rollback_count: Number(raw.rollback_count) || 0,
        permanent_delete_count: Number(raw.permanent_delete_count) || 0,
        soft_link_count: Number(raw.soft_link_count) || 0,
        share_count: Number(raw.share_count) || 0,
        recyclable_count: Number(raw.recyclable_count) || 0,
        irreversible: Boolean(raw.irreversible),
        rollback_samples: Array.isArray(raw.rollback_samples) ? raw.rollback_samples : [],
    };
}

/**
 * GET /api/v1/knowledge/space/{space_id}/delete-preflight
 */
export async function getSpaceDeleteImpactApi(spaceId: string): Promise<DeleteImpactSummary> {
    const res = await request.get<ApiResponse<DeleteImpactSummary>>(
        `/api/v1/knowledge/space/${spaceId}/delete-preflight`
    );
    return normalizeDeleteImpact(res?.data);
}

/**
 * GET /api/v1/knowledge/space/{space_id}/folders/{folder_id}/delete-preflight
 */
export async function getFolderDeleteImpactApi(
    spaceId: string,
    folderId: string
): Promise<DeleteImpactSummary> {
    const res = await request.get<ApiResponse<DeleteImpactSummary>>(
        `/api/v1/knowledge/space/${spaceId}/folders/${folderId}/delete-preflight`
    );
    return normalizeDeleteImpact(res?.data);
}

/**
 * Pin / unpin a space
 * POST /api/v1/knowledge/space/{space_id}/set-pin
 * @param is_pined - true to pin, false to unpin (backend field name: is_pined)
 */
export async function pinSpaceApi(space_id: string, is_pined: boolean): Promise<void> {
    await request.post(`/api/v1/knowledge/space/${space_id}/set-pin`, { is_pined });
}

// ─────────────────────────────────────────────
// API functions — Directory tree (folders only)
// ─────────────────────────────────────────────

/** Folder node returned by the directory-tree API (file_type=0 filter) */
export interface KnowledgeFolderNode {
    id: number;
    file_name: string;
    /** 0 = directory, 1 = file */
    file_type: 0 | 1;
    file_size: number | null;
    created_at?: string;
    updated_at?: string;
}

/**
 * List direct-child folders of a space (file_type=0).
 * Used exclusively by the KnowledgeTree left-side panel.
 */
export async function listKnowledgeFolders(params: {
    space_id: string | number;
    parent_id?: string | number | null;
    /**
     * Status filter — must mirror what the right-side file panel sends so the
     * tree and the panel stay consistent. Backend now enforces restricted-status
     * visibility per role; omit to let the backend decide.
     */
    file_status?: number[];
}): Promise<{ items: KnowledgeFolderNode[]; total: number }> {
    if (!params.space_id) return { items: [], total: 0 };
    const res = await request.get<any>(
        `/api/v1/knowledge/space/${params.space_id}/children`,
        {
            params: {
                parent_id: params.parent_id != null && params.parent_id !== "" ? params.parent_id : undefined,
                file_type: 0,
                page: 1,
                page_size: 200,
                order_field: "file_name",
                order_sort: "asc",
                file_status: params.file_status?.length ? params.file_status : undefined,
            },
            paramsSerializer: request.paramsSerializer,
        }
    );
    const payload: any = res?.data ?? res ?? {};
    const list: any[] = Array.isArray(payload)
        ? payload
        : Array.isArray(payload?.data)
            ? payload.data
            : Array.isArray(payload?.list)
                ? payload.list
                : [];
    const total = Number(payload?.total ?? list.length);
    const items: KnowledgeFolderNode[] = list.map((raw: any) => ({
        id: Number(raw?.id ?? 0),
        file_name: String(raw?.name ?? raw?.file_name ?? ""),
        file_type: (raw?.file_type === 0 || raw?.type === "folder") ? 0 : 1,
        file_size: raw?.file_size ?? raw?.size ?? null,
        created_at: raw?.create_time,
        updated_at: raw?.update_time,
    }));
    return { items, total };
}

/**
 * Get items (folders and files) under a space directory
 * If parent_id is omitted, returns root-level items
 */
// F027: cursor-based pagination.
//   request:  { space_id, parent_id?, cursor?, page_size, order_field, order_sort, file_status? }
//   response: { data: KnowledgeFile[], page_size, has_more, next_cursor }
//   The legacy `total` / `page` fields are gone (spec AC-03).

function requireStrictSpaceListSuccess(response: { status_code?: number; status_message?: string }, strict?: boolean) {
    if (strict && response?.status_code !== undefined && response.status_code !== 200) {
        throw Object.assign(new Error(response.status_message || "file list request failed"), { status_code: response.status_code });
    }
}

export async function getSpaceChildrenApi(params: {
    space_id: string;
    parent_id?: string;
    file_ids?: Array<string | number>;
    page?: number;
    cursor?: string | null;
    page_size?: number;
    order_field?: string;
    order_sort?: string;
    file_status?: number[];
    strictErrors?: boolean;
}): Promise<{
    data: KnowledgeFile[];
    page_size: number;
    has_more: boolean;
    next_cursor: string | null;
    can_reorder_folders: boolean;
}> {
    const { space_id, ...queryParams } = params;
    if (!space_id) {
        return { data: [], page_size: queryParams.page_size ?? 20, has_more: false, next_cursor: null, can_reorder_folders: false };
    }
    const res = await request.get<ApiResponse<any>>(
        `/api/v1/knowledge/space/${space_id}/children`,
        {
            params: {
                parent_id: queryParams.parent_id,
                cursor: queryParams.cursor || undefined,
                page_size: queryParams.page_size,
                order_field: queryParams.order_field,
                order_sort: queryParams.order_sort,
                file_status: queryParams.file_status?.length ? queryParams.file_status : undefined,
                file_ids: queryParams.file_ids?.length ? queryParams.file_ids.map(Number) : undefined,
            },
            paramsSerializer: request.paramsSerializer,
            ...(queryParams.strictErrors ? { skip403Redirect: true } : {}),
        }
    );
    requireStrictSpaceListSuccess(res, queryParams.strictErrors);
    const payload: any = res?.data ?? {};
    const list = extractList<RawSpaceChild>(payload);
    return {
        data: list.map(raw => mapChild(raw, space_id)),
        page_size: Number(payload?.page_size ?? queryParams.page_size ?? 20),
        has_more: !!payload?.has_more,
        next_cursor: payload?.next_cursor ?? null,
        can_reorder_folders: Boolean(payload?.can_reorder_folders),
    };
}

/**
 * Read-only portal tree for discoverable public/department spaces. Department
 * files are returned with a safe metadata projection and content_access flag.
 */
export async function getPortalSpaceChildrenApi(params: {
    space_id: string;
    parent_id?: string;
    cursor?: string | null;
    page_size?: number;
}): Promise<{ data: KnowledgeFile[]; page_size: number; has_more: boolean; next_cursor: string | null }> {
    const res = await request.get<ApiResponse<any>>(
        `/api/v1/knowledge/shougang-portal/qa/spaces/${params.space_id}/children`,
        {
            params: {
                discovery_scope: "public_and_department",
                parent_id: params.parent_id ? Number(params.parent_id) : undefined,
                cursor: params.cursor || undefined,
                page_size: params.page_size,
            },
        },
    );
    const payload: any = res?.data ?? res ?? {};
    const list = extractList<RawSpaceChild>(payload);
    return {
        data: list.map((raw) => mapChild(raw, params.space_id)),
        page_size: Number(payload?.page_size ?? params.page_size ?? 20),
        has_more: Boolean(payload?.has_more),
        next_cursor: payload?.next_cursor ?? null,
    };
}

export interface SpaceFileActionPermission {
    fileId: string;
    permissionIds: string[];
}

/**
 * Query action permissions for files that the portal has already rendered in
 * a public knowledge space.  This is intentionally separate from list loading
 * so the public-space sidebar remains read-only and fast on first paint.
 */
export async function getPublicSpaceFilePermissionsApi(params: {
    space_id: string | number;
    file_ids: Array<string | number>;
    signal?: AbortSignal;
}): Promise<SpaceFileActionPermission[]> {
    const fileIds = Array.from(new Set(
        params.file_ids
            .map((id) => Number(id))
            .filter((id) => Number.isInteger(id) && id > 0),
    ));
    if (!params.space_id || fileIds.length === 0) return [];

    const res = await request.post(
        `/api/v1/knowledge/space/${params.space_id}/file-permissions`,
        { file_ids: fileIds },
        { signal: params.signal },
    ) as ApiResponse<{ permissions?: any[] }> & { permissions?: any[] };
    const payload: any = res?.data ?? res ?? {};
    const permissions = Array.isArray(payload?.permissions) ? payload.permissions : [];
    return permissions
        .map((item) => ({
            fileId: String(item?.file_id ?? item?.fileId ?? ""),
            permissionIds: Array.isArray(item?.permission_ids ?? item?.permissionIds)
                ? (item.permission_ids ?? item.permissionIds).map(String)
                : [],
        }))
        .filter((item) => item.fileId);
}

export async function getSpaceFileCountApi(spaceId: string, parentId?: string): Promise<number> {
    if (!spaceId) return 0;
    const query = new URLSearchParams({ direct: "true" });
    if (parentId) query.set("parent_id", parentId);
    const res = await request.get(
        `/api/v1/knowledge/space/${spaceId}/file-count?${query.toString()}`,
    ) as ApiResponse<{ file_num?: number; fileNum?: number }>;
    const payload: { file_num?: number; fileNum?: number } = res?.data ?? {};
    return Number(payload.file_num ?? payload.fileNum ?? 0);
}

export async function getSpaceFolderStatsApi(params: {
    space_id: string;
    folder_ids: Array<string | number>;
    file_status?: number[];
    keyword?: string;
    tag_ids?: number[];
}): Promise<KnowledgeFolderStats[]> {
    const folderIds = Array.from(new Set(
        params.folder_ids
            .map((id) => Number(id))
            .filter((id) => Number.isFinite(id) && id > 0),
    ));
    if (!params.space_id || folderIds.length === 0) return [];

    const payload: {
        folder_ids: number[];
        file_status?: number[];
        keyword?: string;
        tag_ids?: number[];
    } = { folder_ids: folderIds };
    if (params.file_status?.length) {
        payload.file_status = params.file_status;
    }
    const keyword = params.keyword?.trim();
    if (keyword) {
        payload.keyword = keyword;
    }
    if (params.tag_ids?.length) {
        payload.tag_ids = params.tag_ids;
    }

    const res = await request.post(
        `/api/v1/knowledge/space/${params.space_id}/folder-stats`,
        payload,
    ) as ApiResponse<{ stats?: any[] }> & { stats?: any[] };
    const responsePayload: any = res?.data ?? res ?? {};
    const stats = Array.isArray(responsePayload?.stats) ? responsePayload.stats : [];
    return stats.map((raw) => ({
        folderId: String(raw?.folder_id ?? raw?.folderId ?? ""),
        fileNum: Number(raw?.file_num ?? raw?.fileNum ?? 0),
        successFileNum: Number(raw?.success_file_num ?? raw?.successFileNum ?? 0),
        visibleSuccessFileNum: Number(raw?.visible_success_file_num ?? raw?.visibleSuccessFileNum ?? 0),
        processingFileNum: Number(raw?.processing_file_num ?? raw?.processingFileNum ?? 0),
    })).filter((item) => item.folderId);
}

/**
 * Load recursive folder counts for a portal-discoverable public or department
 * space without requiring the generic folder can_read permission.
 */
export async function getPortalSpaceFolderStatsApi(params: {
    space_id: string | number;
    folder_ids: Array<string | number>;
}): Promise<KnowledgeFolderStats[]> {
    const folderIds = Array.from(new Set(
        params.folder_ids
            .map((id) => Number(id))
            .filter((id) => Number.isFinite(id) && id > 0),
    ));
    if (!params.space_id || folderIds.length === 0) return [];

    const res = await request.post(
        `/api/v1/knowledge/shougang-portal/qa/spaces/${params.space_id}/folder-stats`,
        { folder_ids: folderIds },
        {
            params: {
                discovery_scope: "public_and_department",
            },
        },
    ) as ApiResponse<{ stats?: any[] }> & { stats?: any[] };
    const responsePayload: any = res?.data ?? res ?? {};
    const stats = Array.isArray(responsePayload?.stats) ? responsePayload.stats : [];
    return stats.map((raw) => ({
        folderId: String(raw?.folder_id ?? raw?.folderId ?? ""),
        fileNum: Number(raw?.file_num ?? raw?.fileNum ?? 0),
        successFileNum: Number(raw?.success_file_num ?? raw?.successFileNum ?? 0),
        visibleSuccessFileNum: Number(
            raw?.resolved_file_count ?? raw?.resolvedFileCount ?? 0,
        ),
        processingFileNum: 0,
    })).filter((item) => item.folderId);
}

/**
 * Search children (folders and files) within a space.
 * Backend: GET /api/v1/knowledge/space/{space_id}/search
 */
export async function searchSpaceChildrenApi(params: {
    space_id: string;
    parent_id?: string;
    keyword?: string;
    tag_ids?: number[];
    page?: number;
    page_size?: number;
    order_field?: string;
    order_sort?: string;
    file_status?: number[];
    strictErrors?: boolean;
}): Promise<{ data: KnowledgeFile[]; total: number }> {
    const { space_id, ...queryParams } = params;
    if (!space_id) return { data: [], total: 0 };

    const res = await request.get<ApiResponse<{ data: RawSpaceChild[]; total: number }>>(
        `/api/v1/knowledge/space/${space_id}/search`,
        {
            params: {
                parent_id: queryParams.parent_id,
                page: queryParams.page,
                page_size: queryParams.page_size,
                keyword: queryParams.keyword || undefined,
                tag_ids: queryParams.tag_ids?.length ? queryParams.tag_ids : undefined,
                order_field: queryParams.order_field,
                order_sort: queryParams.order_sort,
                file_status: queryParams.file_status?.length ? queryParams.file_status : undefined,
            },
            paramsSerializer: request.paramsSerializer,
            ...(queryParams.strictErrors ? { skip403Redirect: true } : {}),
        }
    );

    requireStrictSpaceListSuccess(res, queryParams.strictErrors);
    const payload: any = res?.data ?? {};
    const list = extractList<RawSpaceChild>(payload);
    return {
        data: list.map(raw => mapChild(raw, space_id)),
        total: Number(payload?.total ?? list.length),
    };
}

// ─────────────────────────────────────────────
// API functions — Folder management
// ─────────────────────────────────────────────

/**
 * Create a new folder inside a space
 */
export async function createFolderApi(
    space_id: string,
    data: { name: string; parent_id?: string | null }
): Promise<KnowledgeFile> {
    const res = await request.post(
        `/api/v1/knowledge/space/${space_id}/folders`,
        {
            name: data.name,
            parent_id: data.parent_id ? Number(data.parent_id) : null,
        }
    ) as ApiResponse<RawSpaceChild> & { message?: string; msg?: string };
    if (res?.status_code !== undefined && res.status_code !== 200) {
        throw new Error(res.status_message || res.message || res.msg || "create folder failed");
    }
    if (!res?.data) {
        throw new Error("create folder failed: missing data");
    }
    return mapChild(res.data, space_id);
}

/**
 * Rename a folder
 * Backend: POST /api/v1/knowledge/space/{space_id}/folders/{folder_id}/rename
 */
export async function renameFolderApi(
    space_id: string,
    folder_id: string,
    name: string
): Promise<void> {
    return withKnowledgeMutationLog(
        "rename-folder",
        { method: "POST", space_id, folder_id, name },
        async () => {
            const res = await request.post(
                `/api/v1/knowledge/space/${space_id}/folders/${folder_id}/rename`,
                { name }
            ) as ApiResponse<RawSpaceChild> & { message?: string; msg?: string };
            if (res?.status_code !== undefined && res.status_code !== 200) {
                throw new Error(res.status_message || res.message || res.msg || "rename folder failed");
            }
        }
    );
}

/**
 * Delete a folder (recursively deletes all children)
 * Backend: POST /api/v1/knowledge/space/{space_id}/folders/{folder_id}/delete
 */
export async function deleteFolderApi(space_id: string, folder_id: string): Promise<void> {
    return withKnowledgeMutationLog(
        "delete-folder",
        { method: "POST", space_id, folder_id },
        async () => {
            const res = await request.post(
                `/api/v1/knowledge/space/${space_id}/folders/${folder_id}/delete`
            ) as ApiResponse<null> & { message?: string; msg?: string };
            if (res?.status_code !== undefined && res.status_code !== 200) {
                throw new Error(res.status_message || res.message || res.msg || "delete folder failed");
            }
        }
    );
}

// ─────────────────────────────────────────────
// API functions — File management
// ─────────────────────────────────────────────

/**
 * Step 1: Upload a file to the server and get back its server path
 * Returns the upload response containing file_path to use in addFilesApi
 */
export async function uploadFileToServerApi(
    space_id: string,
    file: File,
    /**
     * Explicit filename for the multipart part. Defaults to `file.name`.
     * Pass this when uploading Files from a `<input webkitdirectory>` picker —
     * Chromium otherwise uses `file.webkitRelativePath` (e.g. `Docs/a.pdf`)
     * as the multipart filename, which the backend persists verbatim.
     */
    filename?: string,
    options?: {
        onProgress?: (percent: number) => void;
    },
): Promise<UploadFileResponse> {
    const formData = new FormData();
    formData.append("file", file, filename ?? file.name);
    const res = await request.postMultiPart(`/api/v1/knowledge/upload/${space_id}`, formData, {
        onUploadProgress: (progressEvent) => {
            const total = progressEvent.total ?? file.size;
            if (!total || !options?.onProgress) {
                return;
            }
            const percent = Math.min(99, Math.round((progressEvent.loaded * 100) / total));
            options.onProgress(percent);
        },
    }) as ApiResponse<UploadFileResponse> & { message?: string; msg?: string };
    if (res?.status_code !== undefined && res.status_code !== 200) {
        // Preserve status_code and data so the caller can render the localized
        // backend message via i18n (e.g. api_errors.19403 with used_gb/quota_gb)
        // instead of falling through to a generic "upload failed" toast.
        const err = new Error(res.status_message || res.message || res.msg || "upload file failed");
        (err as any).statusCode = res.status_code;
        (err as any).errorData = res.data;
        throw err;
    }
    if (!res?.data?.file_path) {
        throw new Error("upload file failed: missing file path");
    }
    return res.data;
}

/**
 * Step 2: Register uploaded file paths into a knowledge space
 */
export async function addFilesApi(
    space_id: string,
    data: UploadFileRegistrationMetadata & { file_path: string[]; parent_id?: number | null }
): Promise<KnowledgeFile[]> {
    const res = await request.post(
        `/api/v1/knowledge/space/${space_id}/files`,
        data,
        { showError: true } as any
    ) as ApiResponse<RawSpaceChild[]> & { message?: string; msg?: string };
    if (res?.status_code !== undefined && res.status_code !== 200) {
        throw new Error(res.status_message || res.message || res.msg || "register files failed");
    }
    const payload: any = res?.data ?? {};
    const list = extractList<RawSpaceChild>(payload);
    return list.map(raw => {
        const file = mapChild(raw, space_id);
        // Preserve raw object for status 3 (duplicate) so retry API can use it
        if (raw?.status === 3) {
            (file as any)._raw = raw;
        }
        return file;
    });
}

export async function importWebLinkApi(
    space_id: string,
    data: { url: string; title?: string; parent_id?: number | null; file_category_code?: string; overwrite?: boolean }
): Promise<KnowledgeFile> {
    const res = await request.post(
        `/api/v1/knowledge/space/${space_id}/web-links`,
        data,
        { showError: false } as any
    ) as ApiResponse<RawSpaceChild> & { message?: string; msg?: string };
    if (res?.status_code !== undefined && res.status_code !== 200) {
        const error = new Error(res.status_message || res.message || res.msg || "import web link failed") as Error & {
            status_code?: number;
            status_message?: string;
        };
        error.status_code = res.status_code;
        error.status_message = res.status_message;
        throw error;
    }
    return mapChild(res.data, space_id);
}

export async function recommendUploadFoldersApi(
    space_id: string,
    data: { files: UploadFolderRecommendationFileReq[] },
): Promise<{ items: UploadFolderRecommendationItem[] }> {
    const res = await request.post(
        `/api/v1/knowledge/space/${space_id}/upload-folder-recommendations`,
        data,
    ) as ApiResponse<{ items: any[] }> & { message?: string; msg?: string };
    if (res?.status_code !== undefined && res.status_code !== 200) {
        throw new Error(res.status_message || res.message || res.msg || "recommend upload folders failed");
    }
    const items = Array.isArray(res?.data?.items) ? res.data.items : [];
    return {
        items: items.map((item: any) => ({
            clientFileId: String(item?.client_file_id ?? ""),
            fileName: String(item?.file_name ?? ""),
            recommendedFolderId: item?.recommended_folder_id !== undefined && item?.recommended_folder_id !== null
                ? String(item.recommended_folder_id)
                : null,
            recommendedFolderName: String(item?.recommended_folder_name ?? "根目录"),
            recommendedFolderPath: String(item?.recommended_folder_path ?? "根目录"),
            reason: String(item?.reason ?? ""),
        })),
    };
}

export async function listMyUploadedFilesApi(params: {
    page?: number;
    pageSize?: number;
    keyword?: string;
    status?: number;
} = {}): Promise<{ data: UploadedFileRecord[]; total: number }> {
    const res = await request.get<ApiResponse<{ data: any[]; total: number }>>(
        "/api/v1/knowledge/space/my-uploaded-files",
        {
            params: {
                page: params.page,
                page_size: params.pageSize,
                keyword: params.keyword || undefined,
                status: params.status,
            },
            paramsSerializer: request.paramsSerializer,
        },
    );
    const payload: any = res?.data ?? {};
    const list = extractList<any>(payload);
    return {
        data: list.map((raw) => ({
            ...mapChild(raw, String(raw?.knowledge_id ?? raw?.space_id ?? "")),
            spaceName: String(raw?.knowledge_name ?? raw?.space_name ?? ""),
            spaceLevel: raw?.space_level ? raw.space_level as SpaceLevel : undefined,
            folderPathName: String(raw?.folder_path_name ?? raw?.recommended_folder_path ?? "根目录"),
            businessDomainCodes: Array.isArray(raw?.business_domain_codes)
                ? raw.business_domain_codes
                    .map((code: unknown) => String(code ?? "").trim().toUpperCase())
                    .filter(Boolean)
                : [],
        })),
        total: Number(payload?.total ?? list.length),
    };
}

export async function getKnowledgeParseQueuePositionsApi(
    knowledgeId: string | number,
    fileIds: number[],
): Promise<KnowledgeParseQueuePositionsResponse> {
    const res = await request.get<ApiResponse<{
        items: Array<{
            file_id: number;
            state: KnowledgeParseQueuePositionState;
            ahead_waiting_count: number | null;
        }>;
        active_count: number;
        waiting_count?: number | null;
        approximate: true;
        as_of: string;
    }>>(`/api/v1/knowledge/${knowledgeId}/parse-queue-positions`, {
        params: { file_ids: fileIds },
        paramsSerializer: request.paramsSerializer,
    });
    const payload = res.data;
    return {
        items: payload.items.map((item) => ({
            fileId: item.file_id,
            state: item.state,
            aheadWaitingCount: item.ahead_waiting_count,
        })),
        activeCount: payload.active_count,
        waitingCount: payload.waiting_count ?? null,
        approximate: payload.approximate,
        asOf: payload.as_of,
    };
}

export async function moveUploadedFileFolderApi(
    space_id: string,
    file_id: string,
    target_folder_id: string | null,
): Promise<KnowledgeFile> {
    const numericFolderId = target_folder_id !== null ? Number(target_folder_id) : null;
    const res = await request.post(
        `/api/v1/knowledge/space/${space_id}/files/${file_id}/move-folder`,
        {
            target_folder_id: numericFolderId !== null && Number.isFinite(numericFolderId)
                ? numericFolderId
                : null,
        },
    ) as ApiResponse<RawSpaceChild> & { message?: string; msg?: string };
    if (res?.status_code !== undefined && res.status_code !== 200) {
        throw new Error(res.status_message || res.message || res.msg || "move uploaded file folder failed");
    }
    return mapChild(res?.data ?? {}, space_id);
}

/**
 * Add article(s) to a knowledge space folder
 * POST /api/v1/channel/manager/articles/add_to_knowledge_space
 */
export async function addArticleToKnowledgeApi(
    knowledge_id: string,
    article_ids: string[],
    parent_id?: string | null,
    force_replace?: boolean
): Promise<any> {
    const res = await request.post(`/api/v1/channel/manager/articles/add_to_knowledge_space`, {
        knowledge_id: Number(knowledge_id),
        article_ids,
        parent_id: parent_id ? Number(parent_id) : null,
        ...(force_replace ? { force_replace: true } : {}),
    }, { showError: true } as any);
    if (res?.status_code !== undefined && res.status_code !== 200) {
        throw { response: { data: res } };
    }
    return res;
}

/**
 * Rename a file
 * Backend: POST /api/v1/knowledge/space/{space_id}/files/{file_id}/rename
 */
export async function renameFileApi(
    space_id: string,
    file_id: string,
    name: string
): Promise<void> {
    return withKnowledgeMutationLog(
        "rename-file",
        { method: "POST", space_id, file_id, name },
        async () => {
            await request.post(`/api/v1/knowledge/space/${space_id}/files/${file_id}/rename`, { name });
        }
    );
}

/**
 * Accept the AI-generated alias and promote it to the file name.
 * Backend: POST /api/v1/knowledge/space/{space_id}/files/{file_id}/accept-alias
 */
export async function acceptFileAliasApi(
    space_id: string,
    file_id: string
): Promise<void> {
    return withKnowledgeMutationLog(
        "accept-file-alias",
        { method: "POST", space_id, file_id },
        async () => {
            await request.post(`/api/v1/knowledge/space/${space_id}/files/${file_id}/accept-alias`);
        }
    );
}

/**
 * Reject the AI-generated alias and record it in the file remark.
 * Backend: POST /api/v1/knowledge/space/{space_id}/files/{file_id}/reject-alias
 */
export async function rejectFileAliasApi(
    space_id: string,
    file_id: string
): Promise<void> {
    return withKnowledgeMutationLog(
        "reject-file-alias",
        { method: "POST", space_id, file_id },
        async () => {
            await request.post(`/api/v1/knowledge/space/${space_id}/files/${file_id}/reject-alias`);
        }
    );
}

export interface BatchAliasFailure {
    file_id: number;
    reason_code: string;
    message: string;
}

export interface BatchAliasActionResult {
    succeeded_ids: number[];
    skipped_ids: number[];
    failed: BatchAliasFailure[];
}

/**
 * Accept AI-generated aliases for multiple files.
 * Backend: POST /api/v1/knowledge/space/{space_id}/files/batch-accept-alias
 */
export async function batchAcceptFileAliasApi(
    space_id: string,
    file_ids: number[],
): Promise<BatchAliasActionResult> {
    return withKnowledgeMutationLog(
        "batch-accept-file-alias",
        { method: "POST", space_id, file_ids },
        async () => {
            const res = await request.post(
                `/api/v1/knowledge/space/${space_id}/files/batch-accept-alias`,
                { file_ids },
            ) as ApiResponse<BatchAliasActionResult> & { message?: string; msg?: string };
            if (res?.status_code !== undefined && res.status_code !== 200) {
                throw new Error(
                    res.status_message || res.message || res.msg || "batch accept alias failed",
                );
            }
            const data = (res?.data ?? res) as BatchAliasActionResult;
            return {
                succeeded_ids: data?.succeeded_ids ?? [],
                skipped_ids: data?.skipped_ids ?? [],
                failed: data?.failed ?? [],
            };
        },
    );
}

/**
 * Reject AI-generated aliases for multiple files.
 * Backend: POST /api/v1/knowledge/space/{space_id}/files/batch-reject-alias
 */
export async function batchRejectFileAliasApi(
    space_id: string,
    file_ids: number[],
): Promise<BatchAliasActionResult> {
    return withKnowledgeMutationLog(
        "batch-reject-file-alias",
        { method: "POST", space_id, file_ids },
        async () => {
            const res = await request.post(
                `/api/v1/knowledge/space/${space_id}/files/batch-reject-alias`,
                { file_ids },
            ) as ApiResponse<BatchAliasActionResult> & { message?: string; msg?: string };
            if (res?.status_code !== undefined && res.status_code !== 200) {
                throw new Error(
                    res.status_message || res.message || res.msg || "batch reject alias failed",
                );
            }
            const data = (res?.data ?? res) as BatchAliasActionResult;
            return {
                succeeded_ids: data?.succeeded_ids ?? [],
                skipped_ids: data?.skipped_ids ?? [],
                failed: data?.failed ?? [],
            };
        },
    );
}

/**
 * Delete a single file
 * Backend: POST /api/v1/knowledge/space/{space_id}/files/{file_id}/delete
 */
export async function moveFileApi(
    space_id: string,
    file_id: string,
    target_folder_id: number | null,
): Promise<void> {
    return withKnowledgeMutationLog(
        "move-file",
        { method: "POST", space_id, file_id, target_folder_id },
        async () => {
            const res = await request.post(
                `/api/v1/knowledge/space/${space_id}/files/${file_id}/move-folder`,
                { target_folder_id }
            ) as ApiResponse<unknown> & { message?: string; msg?: string };
            if (res?.status_code !== undefined && res.status_code !== 200) {
                throw new Error(res.status_message || res.message || res.msg || "move file failed");
            }
        }
    );
}

export async function moveFolderApi(
    space_id: string,
    folder_id: string,
    target_folder_id: number | null,
): Promise<void> {
    return withKnowledgeMutationLog(
        "move-folder",
        { method: "POST", space_id, folder_id, target_folder_id },
        async () => {
            const res = await request.post(
                `/api/v1/knowledge/space/${space_id}/folders/${folder_id}/move`,
                { target_folder_id }
            ) as ApiResponse<unknown> & { message?: string; msg?: string };
            if (res?.status_code !== undefined && res.status_code !== 200) {
                throw new Error(res.status_message || res.message || res.msg || "move folder failed");
            }
        }
    );
}

export interface ViolationDeleteRuleOption {
    rule_code: string;
    name: string;
    score: number;
}

export interface ViolationDeleteLibrary {
    space_id: number;
    level: string;
    entry_type: string;
    file_id: number;
}

export interface ViolationDeletePreview {
    file_id: number;
    document_id: number;
    scope_tier: string;
    libraries: ViolationDeleteLibrary[];
    payee_user_id: number | null;
    can_deduct: boolean;
    reason: string | null;
    rule_code: string | null;
    score: number | null;
    rules: ViolationDeleteRuleOption[];
}

export interface ViolationDeleteResult {
    deleted: boolean;
    document_id: number;
    deducted: boolean;
    pending_deduct: boolean;
    reason: string | null;
    scope_tier: string;
    score: number | null;
    rule_code: string | null;
    target_user_id: number | null;
}

async function postViolationDelete<T>(
    fileId: string,
    ruleCode?: string | null,
    commit = false,
    remark?: string | null,
): Promise<T> {
    const res = await request.post(
        `/api/v1/knowledge/space/files/${fileId}/violation-delete${commit ? "" : "/preview"}`,
        {
            rule_code: ruleCode || null,
            remark: commit ? (remark?.trim() || null) : null,
        },
    ) as ApiResponse<T>;
    if (res?.status_code !== undefined && res.status_code !== 200) {
        const error = new Error(res.status_message || "violation delete failed") as Error & { status_code?: number };
        error.status_code = res.status_code;
        throw error;
    }
    return res.data as T;
}

/** 预览违规删除的档位和扣分, 不写库. */
export async function previewViolationDeleteApi(fileId: string, ruleCode?: string): Promise<ViolationDeletePreview> {
    return postViolationDelete<ViolationDeletePreview>(fileId, ruleCode, false);
}

/** 确认违规删除并按规则扣分. 不扣分不要调这个接口, 走原来的删除. */
export async function commitViolationDeleteApi(
    fileId: string,
    ruleCode?: string | null,
    remark?: string | null,
): Promise<ViolationDeleteResult> {
    return postViolationDelete<ViolationDeleteResult>(fileId, ruleCode, true, remark);
}

export async function deleteFileApi(space_id: string, file_id: string): Promise<void> {
    return withKnowledgeMutationLog(
        "delete-file",
        { method: "POST", space_id, file_id },
        async () => {
            await request.post(`/api/v1/knowledge/space/${space_id}/files/${file_id}/delete`);
        }
    );
}

// ─────────────────────────────────────────────
// API functions — Batch operations
// ─────────────────────────────────────────────

/**
 * Batch delete files and/or folders
 */
export async function batchDeleteApi(
    space_id: string,
    data: { file_ids?: number[]; folder_ids?: number[] }
): Promise<void> {
    return withKnowledgeMutationLog(
        "batch-delete",
        { method: "POST", space_id, file_ids: data.file_ids, folder_ids: data.folder_ids },
        async () => {
            const res = await request.post(
                `/api/v1/knowledge/space/${space_id}/files/batch-delete`,
                data
            ) as ApiResponse<null> & { message?: string; msg?: string };
            if (res?.status_code !== undefined && res.status_code !== 200) {
                throw new Error(res.status_message || res.message || res.msg || "batch delete failed");
            }
        }
    );
}

/**
 * Batch move files and/or folders to a target folder (null = space root)
 */
export async function batchMoveApi(
    space_id: string,
    data: { file_ids?: number[]; folder_ids?: number[]; target_folder_id: number | null }
): Promise<void> {
    return withKnowledgeMutationLog(
        "batch-move",
        {
            method: "POST",
            space_id,
            file_ids: data.file_ids,
            folder_ids: data.folder_ids,
            target_folder_id: data.target_folder_id,
        },
        async () => {
            const res = await request.post(
                `/api/v1/knowledge/space/${space_id}/files/batch-move`,
                data
            ) as ApiResponse<null> & { message?: string; msg?: string };
            if (res?.status_code !== undefined && res.status_code !== 200) {
                throw new Error(res.status_message || res.message || res.msg || "batch move failed");
            }
        }
    );
}

/**
 * Batch download files and/or folders (returns a download URL or triggers download)
 */
export async function batchDownloadApi(
    space_id: string,
    data: { file_ids?: number[]; folder_ids?: number[] }
): Promise<string> {
    const res: any = await request.post(
        `/api/v1/knowledge/space/${space_id}/files/batch-download`,
        data
    );
    if (res?.status_code !== undefined && res.status_code !== 200) {
        throw new Error(
            formatApiErrorMessage(res) || res.status_message || res.message || res.msg || "batch download failed",
        );
    }
    // Response: { status_code, data: { url: "/tmp-dir/..." } }
    return res?.data?.url ?? res?.url ?? "";
}

/**
 * Retry duplicate files (replace existing)
 * POST /api/v1/knowledge/space/{space_id}/files/retry
 * @param file_objs - raw file objects from addFilesApi response where status === 3
 */
export async function retryDuplicateFilesApi(
    space_id: string,
    file_objs: any[],
    metadata?: string | UploadFileRegistrationMetadata,
): Promise<void> {
    const uploadMetadata = typeof metadata === "string"
        ? (metadata ? { file_category_code: metadata } : {})
        : (metadata ?? {});
    await request.post(`/api/v1/knowledge/space/${space_id}/files/retry`, {
        file_objs,
        ...uploadMetadata,
    });
}

/**
 * Batch retry failed files/folders
 * POST /api/v1/knowledge/space/{space_id}/files/batch-retry
 */
export async function batchRetryApi(
    space_id: string,
    file_ids: number[]
): Promise<void> {
    await request.post(`/api/v1/knowledge/space/${space_id}/files/batch-retry`, { file_ids });
}

// ─────────────────────────────────────────────
// API functions — File preview
// ─────────────────────────────────────────────

export interface KnowledgeFilePreview {
    original_url: string;
    preview_url: string;
    /**
     * PDF rendition of a Word preview, laid out by LibreOffice the way Word does.
     * Empty when conversion failed or the file predates it — fall back to preview_url.
     */
    pdf_preview_url: string;
    file_source: string;
    source_url: string;
    final_url: string;
    web_title: string;
    media_kind: string;
    html_preview_url: string;
    can_download: boolean;
    entry_type?: KnowledgeDocumentEntryType;
    canonical_document_id?: number | null;
    canonical_version_id?: number | null;
    manager_space_id?: number | null;
    projection_status?: string;
    projection_ready?: boolean;
    capabilities?: Record<string, boolean>;
}

/**
 * Get file preview URLs and source metadata.
 */
export async function getFilePreviewApi(
    space_id: string,
    file_id: string
): Promise<KnowledgeFilePreview> {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const res = await request.get<any>(`/api/v1/knowledge/space/${space_id}/files/${file_id}/preview`);
    const data = res?.data ?? res;
    return {
        original_url: data?.original_url ?? "",
        preview_url: data?.preview_url ?? "",
        pdf_preview_url: data?.pdf_preview_url ?? "",
        file_source: data?.file_source ?? "",
        source_url: data?.source_url ?? "",
        final_url: data?.final_url ?? "",
        web_title: data?.web_title ?? "",
        media_kind: data?.media_kind ?? "",
        html_preview_url: data?.html_preview_url ?? "",
        can_download: data?.can_download ?? false,
        entry_type: data?.entry_type,
        canonical_document_id: data?.canonical_document_id,
        canonical_version_id: data?.canonical_version_id,
        manager_space_id: data?.manager_space_id,
        projection_status: data?.projection_status,
        projection_ready: data?.projection_ready,
        capabilities: data?.capabilities,
    };
}

/** Preview through the portal-specific content gate, which recognizes approval grants. */
export async function getPortalFilePreviewApi(
    space_id: string,
    file_id: string,
): Promise<KnowledgeFilePreview> {
    const res = await request.get<any>(
        `/api/v1/knowledge/shougang-portal/files/${space_id}/${file_id}/preview`,
    );
    const data = res?.data ?? res;
    return {
        original_url: data?.original_url ?? "",
        preview_url: data?.preview_url ?? "",
        pdf_preview_url: data?.pdf_preview_url ?? "",
        file_source: data?.file_source ?? "",
        source_url: data?.source_url ?? "",
        final_url: data?.final_url ?? "",
        web_title: data?.web_title ?? "",
        media_kind: data?.media_kind ?? "",
        html_preview_url: data?.html_preview_url ?? "",
        can_download: data?.can_download ?? false,
        entry_type: data?.entry_type,
        canonical_document_id: data?.canonical_document_id,
        canonical_version_id: data?.canonical_version_id,
        manager_space_id: data?.manager_space_id,
        projection_status: data?.projection_status,
        projection_ready: data?.projection_ready,
        capabilities: data?.capabilities,
    };
}

export type BiShengKnowledgeDownloadEntryPoint =
    | "bisheng_knowledge_list"
    | "bisheng_preview"
    | "bisheng_favorite"
    | "bisheng_version_history";

interface WatermarkedKnowledgeDownloadParams {
    spaceId: string;
    fileId: string;
    entryPoint: BiShengKnowledgeDownloadEntryPoint;
    fallbackFileName?: string;
}

interface WatermarkedKnowledgeDownloadResponse {
    data: Blob;
    headers?: Record<string, unknown> & { get?: (name: string) => unknown };
    status?: number;
}

function getDownloadResponseHeader(
    headers: WatermarkedKnowledgeDownloadResponse["headers"],
    name: string,
): string {
    if (!headers) return "";
    const fromGetter = headers.get?.(name);
    if (typeof fromGetter === "string") return fromGetter;
    const value = headers[name] ?? headers[name.toLowerCase()];
    return typeof value === "string" ? value : "";
}

function sanitizePdfDownloadFileName(fileName?: string): string {
    const leafName = (fileName ?? "").split(/[\\/]/).pop() ?? "";
    const cleanName = leafName.replace(/[\u0000-\u001f\u007f]/g, "").trim();
    const stem = cleanName.replace(/\.[^.]+$/, "").trim() || "document";
    return `${stem}.pdf`;
}

function resolveWatermarkedDownloadFileName(
    contentDisposition: string,
    fallbackFileName?: string,
): string {
    const encodedMatch = contentDisposition.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
    if (encodedMatch?.[1]) {
        try {
            return sanitizePdfDownloadFileName(decodeURIComponent(encodedMatch[1].trim().replace(/^"|"$/g, "")));
        } catch {
            // Fall through to the ASCII or caller-provided filename.
        }
    }
    const asciiMatch = contentDisposition.match(/filename\s*=\s*"([^"]+)"/i);
    return sanitizePdfDownloadFileName(asciiMatch?.[1] || fallbackFileName);
}

async function readDownloadErrorPayload(data: unknown): Promise<Record<string, unknown> | null> {
    if (data instanceof Blob) {
        const text = typeof data.text === "function"
            ? await data.text()
            : await new Promise<string>((resolve, reject) => {
                const reader = new FileReader();
                reader.onload = () => resolve(String(reader.result ?? ""));
                reader.onerror = () => reject(reader.error);
                reader.readAsText(data);
            });
        try {
            return JSON.parse(text) as Record<string, unknown>;
        } catch {
            return null;
        }
    }
    return data && typeof data === "object" ? data as Record<string, unknown> : null;
}

async function toWatermarkedDownloadError(error: unknown): Promise<Error> {
    const response = (error as { response?: { status?: number; data?: unknown } } | null)?.response;
    const payload = await readDownloadErrorPayload(response?.data);
    const statusMessage = typeof payload?.status_message === "string" ? payload.status_message.trim() : "";
    const detail = typeof payload?.detail === "string" ? payload.detail.trim() : "";
    const formatted = !statusMessage && !detail && payload ? formatApiErrorMessage(payload) : "";
    const fallbackByStatus: Record<number, string> = {
        401: "登录状态已失效，请重新登录",
        403: "无权下载该文档",
        404: "文档不存在或已删除",
        409: "PDF 生成失败，请稍后重试",
        429: "下载任务繁忙，请稍后重试",
        500: "PDF 生成失败，请稍后重试",
        503: "下载服务暂不可用，请稍后重试",
        504: "PDF 生成超时，请稍后重试",
    };
    const message = statusMessage
        || detail
        || formatted
        || fallbackByStatus[response?.status ?? 0]
        || "文档下载失败，请稍后重试";
    const normalizedError = new Error(message);
    (normalizedError as Error & { status?: number }).status = response?.status;
    return normalizedError;
}

export async function downloadWatermarkedKnowledgeFileApi(
    params: WatermarkedKnowledgeDownloadParams,
): Promise<void> {
    try {
        const response = await request.getResponse<WatermarkedKnowledgeDownloadResponse>(
            `/api/v1/knowledge/space/${params.spaceId}/files/${params.fileId}/download`,
            {
                params: { entry_point: params.entryPoint },
                responseType: "blob",
            },
        );
        if (!(response.data instanceof Blob)) {
            throw new Error("下载服务未返回有效的 PDF 文件");
        }

        const contentDisposition = getDownloadResponseHeader(response.headers, "content-disposition");
        const fileName = resolveWatermarkedDownloadFileName(contentDisposition, params.fallbackFileName);
        const objectUrl = URL.createObjectURL(response.data);
        const anchor = document.createElement("a");
        try {
            anchor.href = objectUrl;
            anchor.download = fileName;
            document.body.appendChild(anchor);
            anchor.click();
        } finally {
            anchor.remove();
            URL.revokeObjectURL(objectUrl);
        }
    } catch (error) {
        if (error instanceof Error && !(error as Error & { response?: unknown }).response) {
            throw error;
        }
        throw await toWatermarkedDownloadError(error);
    }
}

/**
 * Update a file's encoding (shougang feature). Owner/admin only.
 */
export async function updateFileEncoding(
    spaceId: string,
    fileId: string,
    encoding: string,
    fileSubcategoryCode?: string | null,
): Promise<KnowledgeFile> {
    const res = await request.put(
        `/api/v1/knowledge/space/${spaceId}/files/${fileId}/encoding`,
        {
            encoding,
            ...(fileSubcategoryCode !== undefined ? { file_subcategory_code: fileSubcategoryCode } : {}),
        },
    ) as ApiResponse<any> & { message?: string; msg?: string };
    if (res?.status_code !== undefined && res.status_code !== 200) {
        throw new Error(res.status_message || res.message || res.msg || "update file encoding failed");
    }
    return mapChild(res?.data ?? {}, spaceId);
}

// ─────────────────────────────────────────────────────────────
// Version management (2.6 beta2)
// ─────────────────────────────────────────────────────────────

/** Single entry in a file's version history list */
export interface FileVersionEntry {
    version_id: number;
    version_no: number;
    is_primary: boolean;
    knowledge_file_id: number;
    original_file_name: string;
    file_code?: string | null;
    uploader_name?: string | null;
    uploader_id?: number | null;
    upload_time?: string | null;     // ISO datetime
    status?: number | null;          // mirrors FileStatus numeric values
}

/** Wrapping response from the versions endpoint */
export interface VersionListResponse {
    document_id: number;
    knowledge_id: number;
    title: string;
    doc_code?: string | null;
    current_primary_version_no?: number | null;
    versions: FileVersionEntry[];
}

/**
 * List all versions of a document (identified by any member knowledge_file_id).
 * GET /api/v1/knowledge/space/file/{knowledge_file_id}/versions
 */
export async function getFileVersionsApi(
    knowledge_file_id: number
): Promise<VersionListResponse> {
    const res = await request.get(
        `/api/v1/knowledge/space/file/${knowledge_file_id}/versions`
    ) as ApiResponse<VersionListResponse>;
    return res.data;
}

/** Payload for linking an existing file to a document as a new version */
export interface LinkAsNewVersionPayload {
    knowledge_file_id: number;
    target_document_id: number;
}

/** Response from linking a file as a new document version */
export interface LinkAsNewVersionResponse {
    document_id: number;
    new_version_no: number;
}

/**
 * Link an existing standalone file to a document as a new version.
 * POST /api/v1/knowledge/space/document/link
 *
 * `skip403Redirect` opts out of the global 403 redirect AND routes any non-200
 * business code through the unified interceptor pipeline — it translates
 * api_errors.<code>, toasts it, and rejects the promise so onError fires.
 */
export async function linkAsNewVersionApi(
    payload: LinkAsNewVersionPayload
): Promise<LinkAsNewVersionResponse> {
    const res = await request.post(
        `/api/v1/knowledge/space/document/link`,
        payload,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        { skip403Redirect: true } as any,
    ) as ApiResponse<LinkAsNewVersionResponse>;
    return res.data;
}

/** Response from setting a version as primary */
export interface SetPrimaryResponse {
    document_id: number;
    new_primary_version_no: number;
}

/**
 * Promote a version to primary (the version that represents the document in search / display).
 * POST /api/v1/knowledge/space/version/{version_id}/set-primary
 */
export async function setPrimaryVersionApi(version_id: number): Promise<SetPrimaryResponse> {
    const res = await request.post(
        `/api/v1/knowledge/space/version/${version_id}/set-primary`,
        undefined,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        { skip403Redirect: true } as any,
    ) as ApiResponse<SetPrimaryResponse>;
    return res.data;
}

/**
 * Delete a non-primary version (history record only; does not affect the document).
 * DELETE /api/v1/knowledge/space/version/{version_id}
 */
export async function deleteFileVersionApi(version_id: number): Promise<void> {
    await request.delete(
        `/api/v1/knowledge/space/version/${version_id}`,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        { skip403Redirect: true } as any,
    );
}

/** Document entry returned by the keyword-search endpoint used in the link dialog */
export interface SearchableDocumentEntry {
    document_id: number;
    title: string;
    doc_code?: string | null;
    current_primary_version_no: number;
    primary_uploader_name?: string | null;
    primary_upload_time?: string | null;
    primary_knowledge_file_id: number; // primary version's file id, used for preview
}

/**
 * Search documents within a space by keyword — used to find a target document when linking versions.
 * current_file_id excludes the source file's own document from the results.
 * GET /api/v1/knowledge/space/{space_id}/document/search?keyword=...&current_file_id=...
 */
export async function searchDocumentsApi(
    space_id: number,
    keyword: string,
    current_file_id: number
): Promise<SearchableDocumentEntry[]> {
    const res = await request.get<ApiResponse<SearchableDocumentEntry[]>>(
        `/api/v1/knowledge/space/${space_id}/document/search`,
        { params: { keyword, current_file_id } }
    );
    return extractList<SearchableDocumentEntry>((res as any)?.data ?? res);
}

/** Candidate document entry returned by the similarity recommendation API */
export interface SimilarCandidateEntry {
    target_document_id: number;
    title: string;
    doc_code?: string;
    current_primary_version_no: number;
    similarity: number; // raw simhash similarity
    refined_similarity?: number; // TF-IDF 余弦分数，展示时占 20%，缺失时回退到 SimHash
    primary_uploader_name?: string;
    primary_upload_time?: string;
    primary_knowledge_file_id: number; // primary version's file id, used for preview
    content_file_id?: number;
    can_associate?: boolean;
}

/**
 * Get similar document candidates for a newly uploaded file.
 * GET /api/v1/knowledge/space/file/{file_id}/similar
 */
export async function getSimilarCandidatesApi(file_id: number): Promise<SimilarCandidateEntry[]> {
    const res = await request.get<ApiResponse<SimilarCandidateEntry[]>>(
        `/api/v1/knowledge/space/file/${file_id}/similar`
    );
    return extractList<SimilarCandidateEntry>((res as any)?.data ?? res);
}

/** Entry in the pending-similar-files list for a space */
export interface PendingSimilarFileEntry {
    knowledge_file_id: number;
    file_name: string;
    file_code?: string | null;
    candidate_count: number;
    current_primary_version_no?: number | null;
    primary_uploader_name?: string | null;
    can_associate?: boolean;
}

/**
 * List files in a space that have been flagged as similar (pending user review).
 * GET /api/v1/knowledge/space/{space_id}/similar-pending
 */
export async function getPendingSimilarFilesApi(space_id: number): Promise<PendingSimilarFileEntry[]> {
    const res = await request.get<ApiResponse<PendingSimilarFileEntry[]>>(
        `/api/v1/knowledge/space/${space_id}/similar-pending`
    );
    return extractList<PendingSimilarFileEntry>((res as any)?.data ?? res);
}

// ─────────────────────────────────────────────────────────────
// Version management dialog — reverse-direction merge APIs.
// These mirror the similar/search/link triplet above but restrict candidates
// to single-version documents and absorb the picked document INTO the current
// file's chain (instead of moving the current file into the target chain).
// Used by RelateDocumentPanel (the per-file version management entry).
// ─────────────────────────────────────────────────────────────

/**
 * Top-N single-version similar candidates for the current file's version dialog.
 * GET /api/v1/knowledge/space/file/{file_id}/version-recommendations
 */
export async function getVersionRecommendationsApi(
    file_id: number,
): Promise<SimilarCandidateEntry[]> {
    const res = await request.get<ApiResponse<SimilarCandidateEntry[]>>(
        `/api/v1/knowledge/space/file/${file_id}/version-recommendations`
    );
    return extractList<SimilarCandidateEntry>((res as any)?.data ?? res);
}

/**
 * Search single-version documents (keyword) — version management merge picker.
 * GET /api/v1/knowledge/space/{space_id}/document/version-search?keyword=...&current_file_id=...
 */
export async function searchVersionSourcesApi(
    space_id: number,
    keyword: string,
    current_file_id: number,
): Promise<SearchableDocumentEntry[]> {
    const res = await request.get<ApiResponse<SearchableDocumentEntry[]>>(
        `/api/v1/knowledge/space/${space_id}/document/version-search`,
        { params: { keyword, current_file_id } }
    );
    return extractList<SearchableDocumentEntry>((res as any)?.data ?? res);
}

/** Payload for merging a source document into the current file's chain */
export interface MergeIntoCurrentPayload {
    current_knowledge_file_id: number;
    source_document_id: number;
    force?: boolean;
}

/**
 * Merge a single-version source document into the current file's document chain
 * as its new primary version. Source document is deleted afterwards.
 * POST /api/v1/knowledge/space/version/merge
 */
export async function mergeIntoCurrentApi(
    payload: MergeIntoCurrentPayload,
): Promise<LinkAsNewVersionResponse> {
    const res = await request.post(
        `/api/v1/knowledge/space/version/merge`,
        payload,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        { skip403Redirect: true } as any,
    ) as ApiResponse<LinkAsNewVersionResponse>;
    return res.data;
}

/**
 * Dismiss the similar-file flag for a file (user chose not to link it to any document).
 * POST /api/v1/knowledge/space/file/{file_id}/dismiss-similar
 */
export async function dismissSimilarApi(file_id: number): Promise<void> {
    await request.post(
        `/api/v1/knowledge/space/file/${file_id}/dismiss-similar`,
        undefined,
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        { skip403Redirect: true } as any,
    );
}

/** Result of a batch dismiss-similar call. */
export interface BatchDismissSimilarResponse {
    dismissed_count: number;
    knowledge_file_ids: number[];
}

/**
 * Batch-dismiss the similar-file flag for multiple files (user chose not to link them).
 * POST /api/v1/knowledge/space/file/batch-dismiss-similar
 */
export async function batchDismissSimilarApi(
    file_ids: number[],
): Promise<BatchDismissSimilarResponse> {
    const res = await request.post(
        `/api/v1/knowledge/space/file/batch-dismiss-similar`,
        { knowledge_file_ids: file_ids },
        // eslint-disable-next-line @typescript-eslint/no-explicit-any
        { skip403Redirect: true } as any,
    ) as ApiResponse<BatchDismissSimilarResponse>;
    return res.data;
}

/** 钢铁门户 - 我的收藏文件项 */
export interface PortalFavoriteFile {
    favoriteFileId: string;
    sourceSpaceId: string;
    sourceFileId: string;
    title: string;
    fileName: string;
    status: "valid" | "invalid";
    invalidReason?: "source_deleted";
    updatedAt: string;
}

function mapFavoriteFile(raw: any): PortalFavoriteFile {
    return {
        favoriteFileId: String(raw?.favorite_file_id ?? ""),
        sourceSpaceId: String(raw?.source_space_id ?? ""),
        sourceFileId: String(raw?.source_file_id ?? ""),
        title: raw?.title ?? "",
        fileName: raw?.file_name ?? "",
        status: raw?.status === "invalid" ? "invalid" : "valid",
        invalidReason: raw?.invalid_reason === "source_deleted" ? "source_deleted" : undefined,
        updatedAt: raw?.updated_at ?? "",
    };
}

/**
 * 获取当前用户的收藏文件列表。
 * GET /api/v1/knowledge/shougang-portal/favorites/files
 */
export async function listPortalFavoritesApi(params?: {
    page?: number;
    pageSize?: number;
}): Promise<{ data: PortalFavoriteFile[]; total: number }> {
    const res = await request.get<ApiResponse<any>>(
        `/api/v1/knowledge/shougang-portal/favorites/files`,
        {
            params: { page: params?.page ?? 1, page_size: params?.pageSize ?? 20 },
        },
    );
    const payload: any = res?.data ?? {};
    return {
        data: asArray<any>(payload.data).map(mapFavoriteFile),
        total: payload.total ?? 0,
    };
}

/**
 * 取消收藏。
 * POST /api/v1/knowledge/shougang-portal/favorites/remove
 */
export async function removePortalFavoriteApi(params: {
    sourceSpaceId: string | number;
    sourceFileId: string | number;
}): Promise<{ removed: boolean }> {
    const res = await request.post<ApiResponse<any>>(
        `/api/v1/knowledge/shougang-portal/favorites/remove`,
        {
            source_space_id: Number(params.sourceSpaceId),
            source_file_id: Number(params.sourceFileId),
        },
    );
    const payload: any = res?.data ?? {};
    return { removed: Boolean(payload.removed) };
}


// ─── Sensitive-word pre-check ─────────────────────────────────────────────────

export interface SensitiveWordCheckResult {
    has_violation: boolean;
    violated_texts: string[];
}

/**
 * Check a list of texts (names / file content) against the knowledge-space
 * sensitive-word policy configured in bisheng admin.
 * POST /api/v1/knowledge/space/{spaceId}/sensitive-word-check
 */
export async function checkSensitiveWordsApi(
    spaceId: string | number,
    texts: string[],
): Promise<SensitiveWordCheckResult> {
    const res: ApiResponse<SensitiveWordCheckResult> = await request.post(
        `/api/v1/knowledge/space/${spaceId}/sensitive-word-check`,
        { texts },
    );
    if (res?.status_code !== 200) {
        throw new Error(res?.status_message || "敏感词检查失败");
    }
    const result = res.data;
    if (typeof result?.has_violation !== "boolean" || !Array.isArray(result.violated_texts)
        || result.has_violation !== (result.violated_texts.length > 0)) {
        throw new Error("敏感词检查结果无效");
    }
    if (result.has_violation) {
        const submitted = new Set(texts);
        if (!result.violated_texts.every((text) => submitted.has(text))) {
            throw new Error("敏感词检查结果无效");
        }
    }
    return result;
}

export interface FileUsageStats {
    views: number;
    downloads: number;
    favorites: number;
}

export async function getFileStatsApi(
    spaceId: string | number,
    fileId: string | number,
): Promise<FileUsageStats> {
    const res = await request.get<ApiResponse<FileUsageStats>>(
        `/api/v1/knowledge/space/${spaceId}/files/${fileId}/stats`,
    );
    return res?.data ?? { views: 0, downloads: 0, favorites: 0 };
}

export async function recordPortalDownloadEventApi(
    spaceId: string | number,
    fileId: string | number,
): Promise<void> {
    try {
        await request.post(
            `/api/v1/knowledge/shougang-portal/telemetry/events`,
            {
                event_type: "portal_document_download",
                source_app: "shougang_portal",
                scene: "document_download",
                entry_point: "knowledge_space",
                resource_type: "document",
                space_id: spaceId,
                file_id: fileId,
            },
        );
    } catch {
        // best-effort
    }
}

export interface GlobalSearchSpaceResult {
    space_id: number;
    space_name: string;
    space_level: string;
    space_level_label: string;
    space_level_order: number;
    is_pinned?: boolean;
    is_favorite?: boolean;
}

export interface GlobalSearchFileResult {
    file_id: number;
    file_name: string;
    file_type_ext: string;
    space_id: number;
    space_name: string;
    space_level: string;
    space_level_label: string;
    space_level_order: number;
    folder_path: string[];
}

export interface GlobalSearchResult {
    total: number;
    page: number;
    page_size: number;
    data: GlobalSearchFileResult[];
    space_total?: number;
    spaces?: GlobalSearchSpaceResult[];
}

export async function globalSearchSpaceFilesApi(
    keyword: string,
    page: number = 1,
    pageSize: number = 30,
): Promise<GlobalSearchResult> {
    const res = await request.get<ApiResponse<GlobalSearchResult>>(
        `/api/v1/knowledge/space/global-search`,
        { params: { keyword, page, page_size: pageSize } },
    );
    return res?.data ?? { total: 0, page: 1, page_size: pageSize, data: [], space_total: 0, spaces: [] };
}
