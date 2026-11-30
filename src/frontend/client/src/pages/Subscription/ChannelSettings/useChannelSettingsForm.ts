import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { generateUUID } from "~/utils";
import {
  createManagerChannelApi,
  getChannelDetailApi,
  updateChannelApi,
  type Channel,
  type ChannelDetailResponse,
  type InformationSource,
  ChannelRole,
} from "~/api/channels";
import {
  getCreationPermissionContext,
  getAllResourcePermissionGrants,
  getGrantablePermissionModels,
  getResourcePendingInvites,
  getResourcePermissionContext,
  mutateResourceGrants,
  type GrantablePermissionModel,
  type CreationPermissionContext,
  type PendingInviteItem,
  type ResourcePermissionContext,
} from "~/api/permission";
import {
  usePermissionDraft,
  type PermissionDraftRow,
} from "~/components/permission/usePermissionDraft";
import { useLocalize } from "~/hooks";
import {
  buildChannelSettingsUpdatePayload,
  buildCreateChannelPayload,
  type CreateChannelFormData,
} from "../channelUtils";
import { createApiStatusError, extractApiStatusCode } from "../errorUtils";
import { useCreateChannelForm } from "../hooks/useCreateChannelForm";
import type { KnowledgeSyncDraft } from "../CreateChannel/KnowledgeSyncSection";

const EMPTY_SYNC_DRAFT: KnowledgeSyncDraft = {
  main: { enabled: false, spaces: [] },
  subs: [],
};

interface AuthorizationRecovery {
  channelId: string;
  errorCode: number | null;
}

function toPermissionDraftRows(
  entries: Awaited<ReturnType<typeof getAllResourcePermissionGrants>>,
): PermissionDraftRow[] {
  return entries.map((entry) => ({
    subjectType: entry.subject.type,
    subjectId: Number(entry.subject.id),
    subjectName: entry.subject.name || entry.subject.id,
    modelKey: entry.model.key,
    modelName: entry.model.name,
    modelLevel: entry.model.level,
    includeChildren: entry.source.include_children,
    assigneeId: entry.assignee_id,
    assigneeVersion: entry.assignee_version,
    sourceType: entry.source.type,
    scope: entry.scope,
    inheritedFrom: entry.inherited_from,
    inheritedFromName: entry.inherited_from_name,
    protected: entry.protected,
    editable: entry.editable,
  }));
}

function toChannel(detail: ChannelDetailResponse): Channel {
  return {
    ...detail,
    id: detail.id,
    name: detail.name,
    description: detail.description,
    creator: detail.creator_name,
    creatorId: "",
    subscriberCount: detail.subscriber_count,
    articleCount: detail.article_count,
    unreadCount: 0,
    role: ChannelRole.MEMBER,
    actions: detail.actions ?? [],
    isPinned: false,
    createdAt: detail.create_time ?? "",
    updatedAt: detail.latest_article_update_time ?? "",
    subChannels: [],
  };
}

export function useChannelSettingsForm(channelId?: string) {
  const localize = useLocalize();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const business = useCreateChannelForm();
  const permissionDraft = usePermissionDraft();
  const isEditMode = Boolean(channelId);
  const [knowledgeSync, setKnowledgeSync] = useState<KnowledgeSyncDraft>(EMPTY_SYNC_DRAFT);
  const [hydratedChannelId, setHydratedChannelId] = useState<string>();
  const [businessBaseline, setBusinessBaseline] = useState<{ channelId: string; signature: string }>();
  const [submitting, setSubmitting] = useState(false);
  const [authorizationRecovery, setAuthorizationRecovery] = useState<AuthorizationRecovery | null>(null);
  const [catalogReleaseId, setCatalogReleaseId] = useState<number | null>(null);
  const creationRequestId = useMemo(() => generateUUID(32), []);
  const initBusinessFromChannel = business.initFromChannel;
  const setBusinessSources = business.setSources;
  const resolveBusinessSourcesByIds = business.resolveSourcesByIds;
  const resetPermissionDraft = permissionDraft.reset;

  const detailQuery = useQuery({
    queryKey: ["channel-settings", channelId],
    queryFn: () => getChannelDetailApi(channelId as string),
    enabled: isEditMode,
    retry: false,
  });
  const detail = detailQuery.data;
  const canEditBusiness = !isEditMode || Boolean(detail?.actions?.includes("edit"));
  const canManagePermissions = isEditMode
    ? Boolean(detail?.actions?.includes("manage_permission"))
    : true;
  // The backend returns knowledge_sync only to the actual creator. An owner
  // relation may be granted to another user, so relation names are not an
  // authority signal for this creator-only business setting.
  const isChannelCreator = !isEditMode || detail?.knowledge_sync != null;

  const permissionContextQuery = useQuery<
    ResourcePermissionContext | CreationPermissionContext
  >({
    queryKey: ["channel-settings", channelId ?? "create", "permission-context"],
    queryFn: () => channelId
      ? getResourcePermissionContext("channel", channelId)
      : getCreationPermissionContext("channel"),
    enabled: !isEditMode || canManagePermissions,
    retry: false,
  });
  const relationModelsQuery = useQuery({
    queryKey: ["channel-settings", channelId ?? "create", "relation-models"],
    queryFn: () => getGrantablePermissionModels("channel", channelId as string),
    enabled: isEditMode && canManagePermissions,
    retry: false,
  });
  const permissionQuery = useQuery({
    queryKey: ["channel-settings", channelId, "permissions"],
    queryFn: () => getAllResourcePermissionGrants("channel", channelId as string),
    enabled: isEditMode && canManagePermissions,
    retry: false,
  });
  // Somebody invited to a channel holds nothing until they confirm, so they
  // appear in no grant. Without this the roster is simply missing them and the
  // save looks like it did nothing.
  const pendingInvitesQuery = useQuery({
    queryKey: ["channel-settings", channelId, "pending-invites"],
    queryFn: () => getResourcePendingInvites("channel", channelId as string),
    enabled: isEditMode && canManagePermissions,
    retry: false,
  });

  useEffect(() => {
    if (!detail || hydratedChannelId === detail.id) return;
    let cancelled = false;
    initBusinessFromChannel(toChannel(detail));
    setKnowledgeSync(detail.knowledge_sync ?? EMPTY_SYNC_DRAFT);
    const finishHydration = (sources: InformationSource[]) => {
      if (cancelled) return;
      setBusinessSources(sources);
      setHydratedChannelId(detail.id);
    };
    const sourceInfos = detail.source_infos ?? [];
    if (sourceInfos.length > 0) {
      finishHydration(sourceInfos.map((source) => ({
        id: source.id,
        name: source.source_name || source.name || "",
        avatar: source.source_icon || source.icon,
        type: source.source_type === "wechat" ? "official_account" : "website",
      })));
    } else {
      void resolveBusinessSourcesByIds(detail.source_list ?? []).then(finishHydration);
    }
    return () => { cancelled = true; };
  }, [detail, hydratedChannelId, initBusinessFromChannel, resolveBusinessSourcesByIds, setBusinessSources]);

  useEffect(() => {
    const context = permissionContextQuery.data;
    if (!context) return;
    setCatalogReleaseId(context.catalog_release_id);
    if (!permissionQuery.data || !("resource_version" in context)) return;
    resetPermissionDraft(toPermissionDraftRows(permissionQuery.data), {
      resourceVersion: context.resource_version,
      catalogReleaseId: context.catalog_release_id,
    });
  }, [permissionContextQuery.data, permissionQuery.data, resetPermissionDraft]);

  const relationModels = useMemo<GrantablePermissionModel[]>(
    () => channelId
      ? (relationModelsQuery.data ?? [])
      : (permissionContextQuery.data && "grantable_models" in permissionContextQuery.data
          ? permissionContextQuery.data.grantable_models
          : []),
    [channelId, permissionContextQuery.data, relationModelsQuery.data],
  );
  const showPermissionSection = canManagePermissions && relationModels.length > 0;
  const accessDenied = isEditMode
    && detail != null
    && !canEditBusiness
    && !canManagePermissions;

  const formData = useMemo<CreateChannelFormData>(() => ({
    sources: business.sources,
    channelName: business.channelName.trim(),
    channelDesc: business.channelDesc.trim(),
    visibility: business.visibility,
    publishToSquare: business.publishToSquare,
    contentFilter: business.contentFilter,
    filterGroups: business.filterGroups,
    topFilterRelation: business.topFilterRelation,
    createSubChannel: business.createSubChannel,
    subChannels: business.subChannels,
    knowledgeSync,
  }), [
    business.channelDesc,
    business.channelName,
    business.contentFilter,
    business.createSubChannel,
    business.filterGroups,
    business.publishToSquare,
    business.sources,
    business.subChannels,
    business.topFilterRelation,
    business.visibility,
    knowledgeSync,
  ]);

  const businessSignature = useMemo(() => {
    const payload = buildChannelSettingsUpdatePayload(formData, isChannelCreator);
    // Compare what can be saved, without selection order or generated UI IDs.
    return JSON.stringify({ ...payload, source_list: payload.source_list.slice().sort() });
  }, [formData, isChannelCreator]);

  useEffect(() => {
    if (!channelId || hydratedChannelId !== channelId || businessBaseline?.channelId === channelId) return;
    setBusinessBaseline({ channelId, signature: businessSignature });
  }, [businessBaseline, businessSignature, channelId, hydratedChannelId]);

  const businessReady = hydratedChannelId === channelId && businessBaseline?.channelId === channelId;
  const hasUnsavedChanges = isEditMode && (
    permissionDraft.hasChanges ||
    (canEditBusiness && businessReady && businessBaseline?.signature !== businessSignature)
  );

  const finish = useCallback(async (id: string) => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["channels"] }),
      queryClient.invalidateQueries({ queryKey: ["channel-settings", id] }),
    ]);
    navigate(`/channel/${id}`, { replace: true });
  }, [navigate, queryClient]);

  const submit = useCallback(async () => {
    setSubmitting(true);
    try {
      if (!channelId) {
        const grants = showPermissionSection && formData.visibility !== "private"
          ? permissionDraft.diff.changes.filter((change) => change.op === "ADD")
          : [];
        const result = await createManagerChannelApi({
          ...buildCreateChannelPayload(formData),
          creationRequestId,
          ...(grants.length > 0 && catalogReleaseId != null ? {
            initialPermissions: {
              expected_catalog_release_id: catalogReleaseId,
              grants: grants.map((grant) => ({ model_key: grant.model_key, subject: grant.subject })),
            },
          } : {}),
        });
        if (result.initialPermissionResult?.status === "failed") {
          setAuthorizationRecovery({
            channelId: result.id,
            errorCode: result.initialPermissionResult.errorCode,
          });
          return { status: "permission_failed" as const, channelId: result.id };
        }
        await finish(result.id);
        return { status: "success" as const, channelId: result.id };
      }

      if (canEditBusiness) {
        const updateResult = await updateChannelApi(
          channelId,
          buildChannelSettingsUpdatePayload(formData, isChannelCreator),
        );
        const updateCode = extractApiStatusCode(updateResult);
        if (updateCode && updateCode !== 200) {
          throw createApiStatusError(updateResult);
        }
      }
      if (
        showPermissionSection
        && formData.visibility !== "private"
        && permissionDraft.hasChanges
      ) {
        const latestContext = await getResourcePermissionContext("channel", channelId);
        await mutateResourceGrants("channel", channelId, {
          idempotency_key: generateUUID(32),
          expected_resource_version: latestContext.resource_version,
          expected_catalog_release_id: latestContext.catalog_release_id,
          changes: permissionDraft.diff.changes,
        });
      }
      await finish(channelId);
      return { status: "success" as const, channelId };
    } finally {
      setSubmitting(false);
    }
  }, [
    canEditBusiness,
    channelId,
    catalogReleaseId,
    creationRequestId,
    finish,
    formData,
    isChannelCreator,
    permissionDraft.diff,
    permissionDraft.hasChanges,
    showPermissionSection,
  ]);

  const retryAuthorization = useCallback(async () => {
    if (!authorizationRecovery) return;
    setSubmitting(true);
    try {
      const context = await getResourcePermissionContext("channel", authorizationRecovery.channelId);
      await mutateResourceGrants("channel", authorizationRecovery.channelId, {
        idempotency_key: generateUUID(32),
        expected_resource_version: context.resource_version,
        expected_catalog_release_id: context.catalog_release_id,
        changes: permissionDraft.diff.changes,
      });
      await finish(authorizationRecovery.channelId);
    } finally {
      setSubmitting(false);
    }
  }, [authorizationRecovery, finish, permissionDraft.diff.changes]);

  return {
    localize,
    isEditMode,
    isLoading: (isEditMode && detailQuery.isLoading)
      || (isEditMode && Boolean(detail) && canEditBusiness && !businessReady)
      || permissionContextQuery.isFetching
      || relationModelsQuery.isFetching
      || permissionQuery.isFetching,
    loadError: detailQuery.error || (accessDenied
      ? new Error("Channel settings access denied")
      : null) || (
      isEditMode && canManagePermissions
        ? permissionContextQuery.error || relationModelsQuery.error || permissionQuery.error
        : null
    ),
    business,
    formData,
    hasUnsavedChanges,
    knowledgeSync,
    setKnowledgeSync,
    canEditBusiness,
    canManagePermissions,
    isChannelCreator,
    showPermissionSection,
    relationModels,
    permissionDraft,
    pendingInvites: (pendingInvitesQuery.data ?? []) as PendingInviteItem[],
    submitting,
    authorizationRecovery,
    submit,
    retryAuthorization,
    enterCreatedChannel: authorizationRecovery
      ? () => finish(authorizationRecovery.channelId)
      : undefined,
    cancel: () => navigate("/channel"),
  };
}
