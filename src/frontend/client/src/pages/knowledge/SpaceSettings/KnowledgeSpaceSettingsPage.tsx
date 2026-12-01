import { ProviderSettingsSection } from "./ProviderSettingsSection";
import { settingsLoadErrorMessageKey } from "./settingsLoadError";
import { KnowledgeSpaceAccessMode } from "./KnowledgeSpaceAccessMode";
import { Outlined } from "bisheng-icons";
import { useMemo, useRef, useState, useEffect, type ChangeEvent } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import { VisibilityType } from "~/api/knowledge";
import {
  getCreationDepartmentChildren,
  getCreationUserGroups,
  searchCreationDepartments,
  searchCreationUsers,
  type SubjectType,
} from "~/api/permission";
import { NotificationSeverity } from "~/common";
import { PermissionDraftPanel } from "~/components/permission/PermissionDraftPanel";
import {
  PermissionDraftPickerDialog,
  type PermissionDraftSearchApi,
} from "~/components/permission/PermissionDraftPickerDialog";
import {
  SettingsFooter,
  SettingsSectionHeader,
  SettingsSwitchRow,
} from "~/components/permission/UnifiedPermissionControls";
import type { PermissionDraftRow } from "~/components/permission/usePermissionDraft";
import { Input } from "~/components/ui/Input";
import { Label } from "~/components/ui/Label";
import { Select, Tabs } from "@bisheng/ui";
import { Textarea } from "@bisheng/ui";
import { useAuthContext, useLocalize } from "~/hooks";import useSelectCopy from "~/hooks/useSelectCopy";
import { useToastContext } from "~/Providers";
import { getFullWidthLength, truncateByFullWidth } from "~/utils";
import { showApiError } from "~/api/request";
import { MODULE_PAGE_DESKTOP_COLUMN, MODULE_PAGE_DESKTOP_FRAME } from "~/components/ModuleHome";
import settingsLayout from "~/components/ModuleHome/ModuleSettingsLayout.module.css";
import { resolveSettingsReturnPath } from "../knowledgeUtils";
import { CreatedPermissionFailureState } from "./CreatedPermissionFailureState";
import {
  parseKnowledgeSpaceCustomTags,
  useKnowledgeSpaceSettingsForm,
} from "./useKnowledgeSpaceSettingsForm";

const MAX_NAME_LENGTH = 10;
const MAX_DESCRIPTION_LENGTH = 200;

type SettingsNavItem = {
  id: string;
  label: string;
  Icon: React.ComponentType<{ className?: string }>;
};

/**
 * Section rail, laid out like the design reference: a fixed 176px rail beside
 * one scrolling column, so a long form is navigable without hunting for the
 * section you need.
 *
 * The active entry is derived from the scroll port rather than from
 * IntersectionObserver: sections here can be shorter than the viewport, and an
 * observer leaves the rail highlighting nothing near the end of the page.
 */
function SettingsSectionNav({
  items,
  scrollRef,
  label,
}: {
  items: SettingsNavItem[];
  scrollRef: React.RefObject<HTMLDivElement | null>;
  label: string;
}) {
  const [active, setActive] = useState(items[0]?.id ?? "");

  useEffect(() => {
    const container = scrollRef.current;
    if (!container) return;
    const sync = () => {
      const top = container.getBoundingClientRect().top;
      let current = items[0]?.id ?? "";
      for (const item of items) {
        const section = container.querySelector<HTMLElement>(`[data-settings-section="${item.id}"]`);
        if (section && section.getBoundingClientRect().top - top <= 32) current = item.id;
      }
      // Scrolled to the end: the last entry wins even if its top never crossed
      // the threshold (a short final section would otherwise stay unhighlighted).
      if (container.scrollTop + container.clientHeight >= container.scrollHeight - 4) {
        current = items[items.length - 1]?.id ?? current;
      }
      setActive(current);
    };
    sync();
    container.addEventListener("scroll", sync, { passive: true });
    return () => container.removeEventListener("scroll", sync);
  }, [items, scrollRef]);

  const jump = (id: string) => {
    const section = scrollRef.current?.querySelector<HTMLElement>(`[data-settings-section="${id}"]`);
    section?.scrollIntoView({ block: "start", behavior: "smooth" });
  };

  return (
    <nav
      aria-label={label}
      className="hidden w-44 shrink-0 flex-col gap-1 overflow-y-auto border-r border-border-base bg-[#fafbfc] px-2.5 py-4 min-[900px]:flex"
    >
      {items.map(({ id, label: itemLabel, Icon }) => (
        <button
          key={id}
          type="button"
          aria-current={active === id ? "true" : undefined}
          onClick={() => jump(id)}
          className={`flex items-center gap-2 rounded-md px-2.5 py-2 text-left text-body-sm transition-colors ${
            active === id ? "bg-primary/10 font-medium text-primary" : "text-text-2 hover:bg-fill-1"
          }`}
        >
          <Icon className="size-4 shrink-0" />
          <span className="truncate">{itemLabel}</span>
        </button>
      ))}
    </nav>
  );
}

export function KnowledgeSpaceSettingsPage() {
  const { spaceId } = useParams<{ spaceId?: string }>();
  const { user } = useAuthContext();
  return <SpaceSettingsForm key={JSON.stringify([user?.tenant_id, user?.id, spaceId])} spaceId={spaceId} />;
}

function SpaceSettingsForm({ spaceId }: { spaceId?: string }) {
  const localize = useLocalize();
  const selectCopy = useSelectCopy();
  const navigate = useNavigate();
  const location = useLocation();
  const { user } = useAuthContext();
  const { showToast } = useToastContext();
  const settings = useKnowledgeSpaceSettingsForm(spaceId);
  // Save / cancel / back resume where the user entered from; a direct link
  // falls back to the space root (or the list when creating).
  const returnPath = resolveSettingsReturnPath(
    location.state,
    spaceId ? `/knowledge/space/${spaceId}` : "/knowledge",
  );
  const [pickerOpen, setPickerOpen] = useState(false);
  const [activeSubjectType, setActiveSubjectType] = useState<SubjectType>("user");
  const customTagsInputRef = useRef<HTMLInputElement | null>(null);
  const nameComposingRef = useRef(false);
  const descriptionComposingRef = useRef(false);
  // The form's own scroll port: the rail scrolls *this*, not the window, because
  // the page lives inside the desktop module frame and the window never scrolls.
  const formScrollRef = useRef<HTMLDivElement | null>(null);

  /**
   * Only sections that will actually render get an entry — a rail item that
   * scrolls nowhere is worse than a shorter rail. Each predicate mirrors the
   * condition guarding that section in the JSX below.
   */
  const navItems = useMemo<SettingsNavItem[]>(() => {
    const items: SettingsNavItem[] = [
      { id: "basic", label: localize("com_unified_permission.basic_settings"), Icon: Outlined.Layer },
    ];
    if (settings.autoTagFeatureVisible && settings.canEdit) {
      items.push({
        id: "advanced",
        label: localize("com_unified_permission.advanced_settings"),
        Icon: Outlined.Filter,
      });
    }
    if (settings.canManagePermissions || settings.provider === "weknora") {
      items.push({
        id: "permission",
        label: localize("com_unified_permission.access_and_share"),
        Icon: Outlined.PeopleSafe,
      });
    }
    // Must stay in step with the JSX order: the engine block renders last, so
    // its rail entry belongs last too.
    if (settings.mode === "create" || settings.provider === "weknora") {
      items.push({
        id: "provider",
        label: localize("com_knowledge.provider_settings"),
        Icon: Outlined.Setting,
      });
    }
    return items;
  }, [
    settings.mode,
    settings.provider,
    settings.autoTagFeatureVisible,
    settings.canEdit,
    settings.canManagePermissions,
    localize,
  ]);

  const isPrivate = settings.form.visibility === VisibilityType.PRIVATE;
  const relationModels = useMemo(
    () =>
      settings.relationModels.map((model) => ({
        id: model.key,
        name: model.name,
        level: model.level,
      })),
    [settings.relationModels],
  );
  const creatorRow = useMemo<PermissionDraftRow | null>(() => {
    if (settings.mode !== "create" || !user) return null;
    const numericUserId = Number(user.id);
    const ownerModel =
      relationModels.find((model) => model.id === "owner") ??
      relationModels.find((model) => model.level === 4);
    return {
      subjectType: "user",
      subjectId: Number.isFinite(numericUserId) ? numericUserId : -1,
      subjectName: user.name || user.username || user.email,
      modelKey: ownerModel?.id ?? "owner",
      modelName: ownerModel?.name ?? localize("com_permission.level_owner"),
      modelLevel: ownerModel?.level ?? 4,
      // Same source the backend reports for this row once the space exists, so
      // the roster shows the creator tag in create mode too. Display-only: this
      // row never enters the draft diff.
      sourceType: "creator",
      protected: true,
      editable: false,
    };
  }, [localize, relationModels, settings.mode, user]);
  const displayedPermissionRows = useMemo(
    () => (creatorRow ? [creatorRow, ...settings.permissionRows] : settings.permissionRows),
    [creatorRow, settings.permissionRows],
  );
  const permissionSearchApi = useMemo<PermissionDraftSearchApi | undefined>(
    () =>
      settings.mode === "create"
        ? {
            usersApi: (_type, _id, name, params, config) =>
              searchCreationUsers("knowledge_space", name, params, config),
            departmentChildrenApi: (_type, _id, parentId, config) =>
              getCreationDepartmentChildren("knowledge_space", parentId, config),
            departmentSearchApi: (_type, _id, keyword, limit, config) =>
              searchCreationDepartments("knowledge_space", keyword, limit, config),
            userGroupsApi: (_type, _id, config, params) =>
              getCreationUserGroups("knowledge_space", config, params),
          }
        : undefined,
    [settings.mode],
  );
  const disabledIds = useMemo<Record<SubjectType, number[]>>(
    () => ({
      user: displayedPermissionRows.filter((row) => row.subjectType === "user").map((row) => row.subjectId),
      department: displayedPermissionRows
        .filter((row) => row.subjectType === "department")
        .map((row) => row.subjectId),
      user_group: displayedPermissionRows
        .filter((row) => row.subjectType === "user_group")
        .map((row) => row.subjectId),
    }),
    [displayedPermissionRows],
  );
  const disabledDepartmentSubtreeRootIds = useMemo(
    () =>
      displayedPermissionRows
        .filter((row) => row.subjectType === "department" && row.includeChildren)
        .map((row) => row.subjectId),
    [displayedPermissionRows],
  );

  const handleCustomTagsUpload = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      const text = typeof reader.result === "string" ? reader.result : "";
      settings.updateForm("autoTagCustomText", parseKnowledgeSpaceCustomTags(text).join("\n"));
    };
    reader.readAsText(file);
  };

  const handleSubmit = async () => {
    if (settings.includeTags && settings.autoTagFeatureVisible && settings.form.autoTagEnabled) {
      if (settings.form.autoTagMode === "library" && !settings.form.autoTagLibraryId) {
        showToast({
          message: localize("com_knowledge.auto_tag_library_required"),
          severity: NotificationSeverity.WARNING,
        });
        return;
      }
      if (settings.form.autoTagMode === "custom") {
        const customTags = parseKnowledgeSpaceCustomTags(settings.form.autoTagCustomText);
        if (customTags.length === 0 || customTags.length > 200) {
          showToast({
            message: localize(
              customTags.length === 0
                ? "com_knowledge.auto_tag_custom_tags_required"
                : "com_knowledge.auto_tag_custom_tags_limit",
            ),
            severity: NotificationSeverity.WARNING,
          });
          return;
        }
      }
    }
    try {
      const result = await settings.submit();
      if (settings.mode === "create") {
        if (result && 'operationId' in result) {
          showToast({ message: localize('com_knowledge.provider_create_received'), severity: NotificationSeverity.INFO });
          navigate(returnPath);
          return;
        }
        if (!result || result.initialPermissionResult?.status === "failed") return;
        showToast({
          message: localize("com_knowledge.space_create_success"),
          severity: NotificationSeverity.SUCCESS,
        });
        navigate(`/knowledge/space/${result.id}`);
        return;
      }
      showToast({
        message: localize("com_knowledge.space_updated"),
        severity: NotificationSeverity.SUCCESS,
      });
      navigate(returnPath);
    } catch (error) {
      showApiError(error);
    }
  };

  if (settings.loading) {
    return (
      <div className="flex h-full items-center justify-center text-body text-text-3">
        {localize("com_ui_loading")}
      </div>
    );
  }
  if (settings.loadError) {
    // An unavailable provider is not a permission problem: reading an external
    // space's settings needs WeKnora, and the permission check that guards it
    // (`visible`) already passed. Saying "check your access" for an outage sent
    // an administrator looking for a grant that was never missing.
    return (
      <div role="alert" className="flex h-full items-center justify-center text-body text-danger">
        {localize(settingsLoadErrorMessageKey(settings.loadErrorStatus))}
      </div>
    );
  }
  if (settings.createdSpace?.initialPermissionResult?.status === "failed") {
    return (
      <CreatedPermissionFailureState
        retryStatus={settings.permissionRetryStatus}
        onRetry={settings.retryInitialPermissions}
        onEnter={() => navigate(`/knowledge/space/${settings.createdSpace?.id}`)}
      />
    );
  }

  const disabled = !settings.canEdit;
  const cancel = () => navigate(returnPath);
  const permissionCapabilities = {
    canChangeRelation: true,
    canRemove: true,
    relationModels,
  };

  return (
    <main className={`${MODULE_PAGE_DESKTOP_FRAME} ${settingsLayout.frame} flex h-full min-h-0 bg-white`} data-testid="knowledge-space-settings-page">
      <div className={`${MODULE_PAGE_DESKTOP_COLUMN} ${settingsLayout.content} flex min-h-0 w-full flex-1 flex-col rounded-xl bg-white px-4 pt-4`}>
        <header className={`${settingsLayout.header} flex h-8 shrink-0 items-center gap-3`}>
          <button
            type="button"
            aria-label={localize("back")}
            className="rounded p-1 text-text-2 hover:bg-fill-2"
            onClick={cancel}
          >
            <Outlined.ArrowLeft className="size-4" />
          </button>
          <span className="h-3 w-px bg-border-base" />
          <h1 className="text-body font-medium text-text-1">
            {localize(
              settings.mode === "create"
                ? "com_unified_permission.page_knowledge_create"
                : "com_unified_permission.page_knowledge_settings",
            )}
          </h1>
        </header>

        {/* Rail + column, as in the design reference: the header spans both, the
            rail is fixed, and only the form column scrolls. */}
        <div className="flex min-h-0 flex-1">
          {navItems.length > 1 && (
            <SettingsSectionNav
              items={navItems}
              scrollRef={formScrollRef}
              label={localize(
                settings.mode === "create"
                  ? "com_unified_permission.page_knowledge_create"
                  : "com_unified_permission.page_knowledge_settings",
              )}
            />
          )}
          <div ref={formScrollRef} className={`${settingsLayout.body} min-h-0 flex-1 overflow-y-auto py-4`}>
            <div className={`${settingsLayout.form} mx-auto w-full max-w-[648px] space-y-6`}>
              <section className="scroll-mt-2 space-y-6" data-settings-section="basic" id="settings-section-basic">
                <SettingsSectionHeader kind="basic" title={localize("com_unified_permission.basic_settings")} />
                <div className={`${settingsLayout.fields} space-y-4 px-6 max-[768px]:px-0`}>
                <div className="space-y-2">
                  <Label className="text-body font-medium text-text-1">
                    <span className="mr-1 text-danger">*</span>
                    {localize("com_subscription.knowledge_space_name")}
                  </Label>
                  <div className="relative">
                    <Input
                      value={settings.form.name}
                      disabled={disabled}
                      onCompositionStart={() => {
                        nameComposingRef.current = true;
                      }}
                      onCompositionEnd={(event) => {
                        nameComposingRef.current = false;
                        settings.updateForm(
                          "name",
                          truncateByFullWidth(event.currentTarget.value, MAX_NAME_LENGTH),
                        );
                      }}
                      onChange={(event) =>
                        settings.updateForm(
                          "name",
                          nameComposingRef.current
                            ? event.target.value
                            : truncateByFullWidth(event.target.value, MAX_NAME_LENGTH),
                        )
                      }
                      placeholder={localize("com_subscription.enter_knowledge_space_name")}
                      className="h-8 rounded-md bg-white pr-14 placeholder:text-text-3"
                    />
                    <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-body-sm text-text-3">
                      {Math.ceil(getFullWidthLength(settings.form.name))}/{MAX_NAME_LENGTH}
                    </span>
                  </div>
                </div>
                <div className="space-y-2">
                  <Label className="text-body font-medium text-text-1">
                    {localize("com_subscription.description")}
                  </Label>
                  <Textarea
                    value={settings.form.description}
                    disabled={disabled}
                    onCompositionStart={() => {
                      descriptionComposingRef.current = true;
                    }}
                    onCompositionEnd={(event) => {
                      descriptionComposingRef.current = false;
                      settings.updateForm(
                        "description",
                        truncateByFullWidth(event.currentTarget.value, MAX_DESCRIPTION_LENGTH),
                      );
                    }}
                    onChange={(event) =>
                      settings.updateForm(
                        "description",
                        descriptionComposingRef.current
                          ? event.target.value
                          : truncateByFullWidth(event.target.value, MAX_DESCRIPTION_LENGTH),
                      )
                    }
                    placeholder={localize("com_subscription.enter_knowledge_space_description")}
                  />
                </div>
              </div>
            </section>

            {settings.autoTagFeatureVisible && settings.canEdit && (
              <section className="scroll-mt-2 space-y-6" data-settings-section="advanced" id="settings-section-advanced">
                <SettingsSectionHeader
                  kind="advanced"
                  title={localize("com_unified_permission.advanced_settings")}
                />
                <div className={`${settingsLayout.fields} space-y-4 px-6 max-[768px]:px-0`}>
                  <SettingsSwitchRow
                    label={localize("com_knowledge.auto_tag_generation")}
                    checked={settings.form.autoTagEnabled}
                    onCheckedChange={(checked) => settings.updateForm("autoTagEnabled", checked)}
                  />
                  {settings.form.autoTagEnabled && (
                    <Tabs
                      activeKey={settings.form.autoTagMode}
                      onChange={(value) => settings.updateForm("autoTagMode", value as "library" | "custom")}
                      items={[
                        {
                          key: "library",
                          label: <>{localize("com_knowledge.auto_tag_mode_library")}</>,
                          children: (
                            <div className="mt-3 space-y-2">
                              <Select
                                {...selectCopy}
                                options={settings.tagLibraries.map((library) => ({
                                  value: library.id,
                                  label: library.name,
                                }))}
                                value={settings.form.autoTagLibraryId || null}
                                onChange={(value) =>
                                  value != null && settings.updateForm("autoTagLibraryId", Number(value))
                                }
                                placeholder={localize("com_knowledge.select_auto_tag_library")}
                                aria-label={localize("com_knowledge.select_auto_tag_library")}
                              />
                              {settings.autoTagPreview.length > 0 && (
                                <div className="flex flex-wrap gap-2 text-body-sm text-text-3">
                                  {settings.autoTagPreview.slice(0, 20).map((tag) => (
                                    <span key={tag} className="rounded-full bg-fill-2 px-2 py-1">
                                      {tag}
                                    </span>
                                  ))}
                                </div>
                              )}
                            </div>
                          ),
                        },
                        {
                          key: "custom",
                          label: <>{localize("com_knowledge.auto_tag_mode_custom")}</>,
                          children: (
                            <div className="mt-3 space-y-2">
                              <div className="flex items-center justify-between text-body-sm text-text-3">
                                <span>
                                  {parseKnowledgeSpaceCustomTags(settings.form.autoTagCustomText).length}
                                  /200
                                </span>
                                <button
                                  type="button"
                                  className="inline-flex items-center gap-1 text-blue-500 hover:underline"
                                  onClick={() => customTagsInputRef.current?.click()}
                                >
                                  <Outlined.Upload className="size-4" />
                                  {localize("com_knowledge.upload_txt")}
                                </button>
                                <input
                                  ref={customTagsInputRef}
                                  type="file"
                                  accept=".txt"
                                  className="hidden"
                                  onChange={handleCustomTagsUpload}
                                />
                              </div>
                              <Textarea
                                value={settings.form.autoTagCustomText}
                                onChange={(event) =>
                                  settings.updateForm("autoTagCustomText", event.target.value)
                                }
                                placeholder={localize("com_knowledge.auto_tag_custom_tags_placeholder")}
                                rows={5}
                              />
                            </div>
                          ),
                        },
                      ]}
                    />
                  )}
                </div>
              </section>
            )}

            {(settings.canManagePermissions || settings.provider === 'weknora') && (
              <section className="scroll-mt-2 space-y-6" data-testid="permission-section" data-settings-section="permission" id="settings-section-permission">
                <SettingsSectionHeader
                  kind="permission"
                  title={localize("com_unified_permission.access_and_share")}
                />
                <div className={`${settingsLayout.fields} space-y-4 px-6 max-[768px]:px-0`}>
                  <KnowledgeSpaceAccessMode
                    visibility={settings.form.visibility}
                    mode={settings.mode}
                    isDepartmentSpace={settings.isDepartmentSpace}
                    disabled={!settings.canEdit || !settings.canManagePermissions}
                    isReleased={settings.form.isReleased}
                    onVisibilityChange={(value) => settings.updateForm("visibility", value)}
                    onReleasedChange={(value) => settings.updateForm("isReleased", value)}
                  />
                  {!isPrivate && settings.canManagePermissions && !(settings.mode === 'create' && settings.provider === 'weknora') && (
                    <>
                      <PermissionDraftPanel
                        value={displayedPermissionRows}
                        onChange={(rows) =>
                          settings.replacePermissionRows(
                            settings.mode === "create" ? rows.filter((row) => !row.protected) : rows,
                          )
                        }
                        capabilities={permissionCapabilities}
                        activeSubjectType={activeSubjectType}
                        onActiveSubjectTypeChange={setActiveSubjectType}
                        onAddAuthorization={() => setPickerOpen(true)}
                        canAddAuthorization={settings.canManagePermissions}
                      />
                    </>
                  )}
                </div>
              </section>
            )}

            {/* Engine selection sits last: it is a property of the space as a
                whole rather than of its membership, and on an existing native
                space it renders nothing at all (see ProviderSettingsSection),
                so trailing it keeps the permission block from jumping. */}
            <div className="scroll-mt-2" data-settings-section="provider" id="settings-section-provider">
              <ProviderSettingsSection creating={settings.mode === 'create'} provider={settings.provider}
                onChange={settings.setProvider} disabled={settings.submitting}
                config={settings.mode === 'create' ? settings.preview?.preset?.config : settings.observed?.config}
                failed={settings.preview?.failed} pending={settings.observed?.pending}
                picker={settings.mode === 'create' && settings.preview
                  ? { ...settings.preview, refreshing: !!settings.preview.preset && !settings.preview.fresh }
                  : undefined} />
            </div>
            </div>
          </div>
        </div>

        <SettingsFooter
          centered
          cancelLabel={localize("com_unified_permission.cancel")}
          submitLabel={localize(
            settings.mode === "create"
              ? "com_unified_permission.confirm_create"
              : "com_unified_permission.save",
          )}
          onCancel={cancel}
          onSubmit={() => void handleSubmit()}
          submitting={settings.submitting}
          disabled={!settings.form.name.trim() || (!settings.canEdit && !(settings.canManagePermissions && settings.permissionHasChanges))
            || (settings.mode === 'create' && settings.provider === 'weknora'
              && (!settings.preview.preset || !settings.preview.fresh))}
        />
      </div>

      <PermissionDraftPickerDialog
        open={pickerOpen}
        onOpenChange={setPickerOpen}
        mode={settings.mode === "create" ? "create" : "resource"}
        resourceType="knowledge_space"
        resourceId={spaceId}
        disabledIds={disabledIds}
        disabledDepartmentSubtreeRootIds={disabledDepartmentSubtreeRootIds}
        relationModels={relationModels}
        canAddNonUserSubjects={settings.canAddNonUserSubjects}
        onConfirm={settings.addPermissionRows}
        searchApi={permissionSearchApi}
      />
    </main>
  );
}
