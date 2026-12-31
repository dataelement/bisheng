import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { Button, Checkbox, Input, Pagination, SearchInput, Select, Tooltip } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
import { createPortal } from "react-dom";

import { TreeDepartmentSelect } from "@/components/bs-comp/department";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/bs-ui/dialog";

import { Label } from "@/components/bs-ui/label";
import { usePaginationLocale } from "@/hooks/usePaginationLocale";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/bs-ui/table";
import {
  ADMIN_CHILD_MENUS,
  ADMIN_PARENT_ID,
  SKILL_UPLOAD_MENU_ID,
  TASK_MODE_MENU_ID,
  WORKBENCH_CHILD_MENUS,
  WORKBENCH_PARENT_ID,
} from "./roleMenuSelection";
import { parseRoleQuota } from "./roleQuotaConfig";
import { RoleQuotaFields } from "./RoleQuotaFields";
import type { useRolesController } from "./Roles";

const ROLE_SCROLL_SHADOWS = { pinnedLeft: 148, pinnedRight: 124 };
const ROLE_COLUMN_WIDTHS = [ROLE_SCROLL_SHADOWS.pinnedLeft, 166, 100, 96, 112, 80, 108, 152, 152, ROLE_SCROLL_SHADOWS.pinnedRight];
const ROLE_TABLE_MIN_WIDTH = ROLE_COLUMN_WIDTHS.reduce((total, width) => total + width, 0);
const ROLE_NAME_COLUMN = "xl:sticky xl:left-0 xl:z-[1]";
const ROLE_OPERATIONS_COLUMN = "xl:sticky xl:right-0 xl:z-[1]";

type RoleMenuOption = {
  id: string;
  labelKey: string;
  hintKey?: string;
  children?: readonly RoleMenuOption[];
};

const WORKBENCH_MENU_OPTIONS: readonly RoleMenuOption[] = [
  {
    id: "home",
    labelKey: "menu.workbenchHome",
    children: [
      { id: TASK_MODE_MENU_ID, labelKey: "menu.linsightTaskMode", hintKey: "system.workbenchTaskModeHint" },
    ],
  },
  { id: "apps", labelKey: "menu.workbenchApps", hintKey: "system.workbenchAppsHint" },
  { id: "subscription", labelKey: "menu.workbench1" },
  { id: "knowledge_space", labelKey: "menu.workbench2" },
  {
    id: "capabilities",
    labelKey: "menu.capabilities",
    hintKey: "system.workbenchCapabilitiesHint",
    children: [{ id: SKILL_UPLOAD_MENU_ID, labelKey: "menu.uploadPersonalSkill", hintKey: "system.workbenchSkillUploadHint" }],
  },
  { id: "square", labelKey: "menu.square", hintKey: "system.workbenchSquareHint" },
];

const ADMIN_MENU_OPTIONS: readonly RoleMenuOption[] = [
  { id: "board", labelKey: "menu.board" },
  { id: "build", labelKey: "menu.skills", children: [{ id: "create_app", labelKey: "menu.createApp" }] },
  {
    id: "plugin_workbench",
    labelKey: "menu.pluginWorkbench",
    children: [{ id: "plugin_workbench_cloud", labelKey: "menu.pluginWorkbenchCloud" }],
  },
  {
    id: "knowledge",
    labelKey: "menu.workbench2",
    children: [{ id: "create_knowledge", labelKey: "menu.createKnowledge" }],
  },
  { id: "dataset", labelKey: "menu.dataset" },
  { id: "model", labelKey: "menu.models" },
  { id: "evaluation", labelKey: "menu.evaluation" },
  { id: "mark_task", labelKey: "menu.annotation" },
  { id: "log", labelKey: "menu.log" },
];

interface RoleMenuSectionProps {
  titleKey: string;
  entryKey: string;
  entryHintKey: string;
  approvalHintKey: string;
  approvalEnabled: boolean;
  onApprovalChange: (value: boolean) => void;
  parentId: string;
  childIds: readonly string[];
  options: readonly RoleMenuOption[];
  controlsDisabled: boolean;
  hideInactiveChildren?: boolean;
  controller: Pick<ReturnType<typeof useRolesController>, "t" | "isMenuEnabled" | "toggleMenuGroup" | "toggleMenuItem">;
}

function MenuHint({ text }: { text: string }) {
  return (
    <Tooltip content={text}>
      <Button type="button" variant="text" color="default" size="small" iconOnly aria-label={text}>
        <Outlined.Question aria-hidden="true" size={14} className="text-text-3" />
      </Button>
    </Tooltip>
  );
}

function RoleMenuSection({
  titleKey, entryKey, entryHintKey, approvalHintKey, approvalEnabled, onApprovalChange,
  parentId, childIds, options, controlsDisabled, hideInactiveChildren, controller,
}: RoleMenuSectionProps) {
  const { t, isMenuEnabled, toggleMenuGroup, toggleMenuItem } = controller;
  const isAreaEnabled = isMenuEnabled(parentId);

  const renderMenuOption = (option: RoleMenuOption, disabled: boolean) => (
    <div className="flex min-w-0 items-center gap-1">
      <Checkbox
        label={t(option.labelKey).replace(/\u2002+/g, "")}
        checked={isMenuEnabled(option.id)}
        disabled={disabled}
        onCheckedChange={(checked) => toggleMenuItem(parentId, childIds, option.id, checked === true)}
      />
      {option.hintKey && <MenuHint text={t(option.hintKey)} />}
    </div>
  );

  return (
    <fieldset className="min-w-0 overflow-hidden rounded-xl border border-border-base" aria-label={t(titleKey)}>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-border-base px-4 py-2">
        <h4 className="text-body font-medium text-text-1">{t(titleKey)}</h4>
        <div className="flex items-center gap-1">
          <Checkbox
            label={t("system.menuApprovalMode")}
            checked={approvalEnabled}
            disabled={controlsDisabled}
            onCheckedChange={(checked) => onApprovalChange(checked === true)}
          />
          <MenuHint text={t(approvalHintKey)} />
        </div>
      </div>

      <div className="space-y-3 px-4 pt-4">
        <Checkbox
          label={<span className="font-medium">{t(entryKey)}</span>}
          description={t(entryHintKey)}
          checked={isAreaEnabled}
          disabled={controlsDisabled}
          onCheckedChange={(checked) => toggleMenuGroup(parentId, childIds, checked === true)}
        />
        <ul className="-mx-4 rounded-none">
          {options.map((option) => {
            const optionEnabled = isMenuEnabled(option.id);
            return (
              <li key={option.id} className="grid min-h-11 items-start gap-x-6 gap-y-1 bg-bg-page px-4 py-2 odd:bg-fill-1/60 sm:grid-cols-[minmax(8rem,1fr)_minmax(0,2fr)]">
                {renderMenuOption(option, controlsDisabled || !isAreaEnabled)}
                {option.children && (!hideInactiveChildren || optionEnabled) && (
                  <ul className="ml-3 flex flex-wrap gap-x-4 gap-y-2 border-l border-border-base pl-3 max-[768px]:flex-col sm:ml-0">
                    {option.children.map((child) => (
                      <li key={child.id}>{renderMenuOption(child, controlsDisabled || !isAreaEnabled || !optionEnabled)}</li>
                    ))}
                  </ul>
                )}
              </li>
            );
          })}
        </ul>
      </div>
    </fieldset>
  );
}

interface RolesViewProps {
  controller: ReturnType<typeof useRolesController>;
  headerTarget?: HTMLDivElement | null;
}
export function RolesView({ controller, headerTarget }: RolesViewProps) {
  const {
    requestCloseEditDialog,
    t,
    setKeyword,
    openCreate,
    roles,
    scopeLabel,
    formatKnowledgeSpaceUploadQuota,
    formatChannelCreationLimit,
    formatSpaceCreationLimit,
    creatorLabel,
    fmtTime,
    openEdit,
    onDelete,
    page,
    total,
    setPage,
    loadRoles,
    keyword,
    editOpen,
    setEditOpen,
    activeRole,
    roleName,
    setRoleName,
    roleType,
    setRoleType,
    departmentId,
    setDepartmentId,
    isPlatformAdmin,
    multiTenantEnabled,
    quota,
    setQuota,
    isMenuLoading,
    menuLoadFailed,
    loadRoleMenus,
    workbenchApprovalMode,
    setWorkbenchApprovalMode,
    adminApprovalMode,
    setAdminApprovalMode,
    isSaving,
    submitRole,
  } = controller;
  const paginationLocale = usePaginationLocale();
  const selectLabels = useSelectLabels();
  const userRolesTitle = t("catalog.menuRoles", { ns: "permission" });
  const menuControlsDisabled = isMenuLoading || menuLoadFailed;
  const header = (
    <>
      <div className="flex min-w-0 items-center justify-end gap-3">
        <SearchInput
          className="w-full min-w-0 sm:w-60"
          aria-label={t("system.roleSearchPlaceholder")}
          placeholder={t("system.roleSearchPlaceholder")}
          onChange={(e) => setKeyword(e.target.value)}
        />
        <Button className="shrink-0" onClick={openCreate}>{t("system.roleCreateTitle")}</Button>
      </div>
      <p className="text-body text-text-2">{t("system.userRolesDescription")}</p>
    </>
  );
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex min-h-0 flex-1 flex-col gap-4">
        {headerTarget ? createPortal(header, headerTarget) : headerTarget === undefined ? header : null}
        <Table
          aria-label={userRolesTitle}
          className="table-fixed border-spacing-0 text-body text-text-1"
          containerClassName="min-h-0 rounded-lg"
          scrollShadows={ROLE_SCROLL_SHADOWS}
          style={{ minWidth: ROLE_TABLE_MIN_WIDTH }}
        >
          <colgroup>
            {ROLE_COLUMN_WIDTHS.map((width, index) => <col key={index} style={{ width }} />)}
          </colgroup>
          <TableHeader className="sticky top-0 z-[2] bg-fill-1 [&_th]:h-11 [&_th]:px-3 [&_th]:py-2 [&_th]:text-text-2">
            <TableRow>
              <TableHead className={`bg-fill-1 ${ROLE_NAME_COLUMN}`}>{t("system.roleName")}</TableHead>
              <TableHead>{t("system.roleScope")}</TableHead>
              <TableHead>{t("system.roleListKnowledgeSpaceUploadLimit")}</TableHead>
              <TableHead>{t("system.channelQuotaLimit")}</TableHead>
              <TableHead>{t("system.spaceCreateQuotaLimit")}</TableHead>
              <TableHead>{t("system.userCount")}</TableHead>
              <TableHead>{t("system.creator")}</TableHead>
              <TableHead>{t("createTime")}</TableHead>
              <TableHead>{t("system.changeTime")}</TableHead>
              <TableHead className={`bg-fill-1 text-right ${ROLE_OPERATIONS_COLUMN}`}>
                {t("operations")}
              </TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {roles.length === 0 ? (
              <TableRow hoverable={false}>
                <TableCell colSpan={ROLE_COLUMN_WIDTHS.length} className="h-14 !rounded-none !bg-bg-page text-center text-text-3">
                  {t("build.empty")}
                </TableCell>
              </TableRow>
            ) : (
              roles.map((el) => (
                <TableRow key={el.id} hoverable={false} className="bg-bg-page even:bg-fill-1 [&_td]:h-14 [&_td]:!rounded-none [&_td]:!bg-inherit [&_td]:px-3">
                  <TableCell className={`break-words font-medium ${ROLE_NAME_COLUMN}`}>
                    {el.role_name}
                    {multiTenantEnabled && <div className="text-caption text-text-3">
                      {t(el.role_type === "global" ? "system.roleTypeShared" : "system.roleTypeTenant")}
                      {el.tenant_id != null && ` · ${t("system.roleOwner", { id: el.tenant_id })}`}
                    </div>}
                  </TableCell>
                  <TableCell className="whitespace-normal break-words text-left">
                    {scopeLabel(el)}
                  </TableCell>
                  <TableCell className="whitespace-nowrap tabular-nums">
                    {formatKnowledgeSpaceUploadQuota(el)}
                  </TableCell>
                  <TableCell className="whitespace-nowrap tabular-nums">
                    {formatChannelCreationLimit(el)}
                  </TableCell>
                  <TableCell className="whitespace-nowrap tabular-nums">
                    {formatSpaceCreationLimit(el)}
                  </TableCell>
                  <TableCell>{el.user_count ?? "-"}</TableCell>
                  <TableCell
                    className="min-w-0 overflow-hidden text-ellipsis whitespace-nowrap text-text-3"
                    title={creatorLabel(el)}
                  >
                    {creatorLabel(el)}
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-caption tabular-nums">
                    {fmtTime(el.create_time)}
                  </TableCell>
                  <TableCell className="whitespace-nowrap text-caption tabular-nums">
                    {fmtTime(el.update_time)}
                  </TableCell>
                  <TableCell className={`text-right ${ROLE_OPERATIONS_COLUMN}`}>
                    {el.is_readonly ? (
                      <span className="text-text-3">&mdash;</span>
                    ) : (
                      <div className="flex justify-end gap-2">
                        <Button size="small" variant="link" onClick={() => openEdit(el)}>
                          {t("edit")}
                        </Button>
                        <Button size="small" variant="link" color="danger" disabled={[1, 2].includes(el.id)} onClick={() => onDelete(el)}>
                          {t("delete")}
                        </Button>
                      </div>
                    )}
                  </TableCell>
                </TableRow>
              ))
            )}
          </TableBody>
        </Table>
        <Pagination locale={paginationLocale}
          className="mt-auto w-auto shrink-0 justify-end"
          current={page}
          pageSize={20}
          total={total}
          showTotal={true}
          onChange={(p) => {
            setPage(p);
            loadRoles(p, keyword);
          }}
        />
      </div>

      <Dialog
        open={editOpen}
        onOpenChange={(open) => {
          if (open) {
            setEditOpen(true);
          } else {
            requestCloseEditDialog();
          }
        }}
      >
        <DialogContent
          aria-describedby={undefined}
          className="flex max-h-[85dvh] w-[calc(100%-2rem)] max-w-3xl flex-col border-border-base bg-bg-page text-text-1 dark:bg-bg-page"
        >
          <DialogHeader>
            <DialogTitle className="text-h4 text-text-1">{activeRole ? t("system.roleEditTitle") : t("system.roleCreateTitle")}</DialogTitle>
          </DialogHeader>
          <div className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1">
            <div>
              <Label htmlFor="role-name">{t("system.roleName")}</Label>
              <Input id="role-name" value={roleName} onChange={(e) => setRoleName(e.target.value)} maxLength={128} placeholder={t("system.roleNameInputPlaceholder")} className={"mt-1"} showCount />
            </div>

            {multiTenantEnabled && <div>
              <Label>{t("system.roleType")}</Label>
              {!activeRole && isPlatformAdmin ? (
                <Select
                  {...selectLabels}
                  aria-label={t("system.roleType")}
                  className="mt-1"
                  value={roleType}
                  options={[
                    { value: "tenant", label: t("system.roleTypeTenant") },
                    { value: "global", label: t("system.roleTypeShared") },
                  ]}
                  onChange={(value) => setRoleType(value === "global" ? "global" : "tenant")}
                />
              ) : (
                <p className="mt-1 text-sm">{t(activeRole?.role_type === "global" ? "system.roleTypeShared" : "system.roleTypeTenant")}</p>
              )}
              <p className="mt-1 text-caption text-text-3">{t("system.roleTypeHint")}</p>
            </div>}

            <div>
              <Label>{t("system.roleScope")}</Label>
              <p className="mt-1 text-caption text-text-3">{t(multiTenantEnabled ? "system.roleScopeHint" : "system.roleScopeHintSingle")}</p>
              <TreeDepartmentSelect
                modal={false}
                className="mt-1"
                value={departmentId === "none" ? null : Number(departmentId)}
                onChange={(id) => setDepartmentId(id == null ? "none" : String(id))}
                allowNone={isPlatformAdmin}
                noneLabel={t("system.scopeAllDepartments")}
                placeholder={t("system.treeDepartmentSelectPlaceholder")}
                emptyText={t("system.treeDepartmentSelectEmpty")}
              />
            </div>

            <section className="space-y-4" aria-label={t("system.menuPermissionSection")}>
              <h3 className="text-h4 text-text-1">{t("system.menuPermissionSection")}</h3>
              {isMenuLoading && (
                <LoadingState size="panel" label={t("system.roleMenuLoading")} className="text-caption text-text-3" />
              )}
              {menuLoadFailed && activeRole && (
                <div className="flex items-center gap-3 text-caption text-danger">
                  <span>{t("system.roleMenuLoadFailed")}</span>
                  <Button
                    type="button"
                    variant="link"
                    size="small"
                    onClick={() => void loadRoleMenus(activeRole, parseRoleQuota(activeRole.quota_config))}
                  >
                    {t("retry")}
                  </Button>
                </div>
              )}
              <RoleMenuSection
                titleKey="system.workbenchMenuAuthorization"
                entryKey="menu.workspace"
                entryHintKey="system.workbenchMenuEntryHint"
                approvalHintKey="system.menuApprovalModeWorkbenchHint"
                approvalEnabled={workbenchApprovalMode}
                onApprovalChange={setWorkbenchApprovalMode}
                parentId={WORKBENCH_PARENT_ID}
                childIds={WORKBENCH_CHILD_MENUS}
                options={WORKBENCH_MENU_OPTIONS}
                controlsDisabled={menuControlsDisabled}
                controller={controller}
              />
              <p className="text-xs text-text-3">{t("system.workbenchAppsHint")}</p>
              <RoleMenuSection
                titleKey="system.adminMenuAuthorization"
                entryKey="system.adminSpace"
                entryHintKey="system.adminMenuEntryHint"
                approvalHintKey="system.menuApprovalModeAdminHint"
                approvalEnabled={adminApprovalMode}
                onApprovalChange={setAdminApprovalMode}
                parentId={ADMIN_PARENT_ID}
                childIds={ADMIN_CHILD_MENUS}
                options={ADMIN_MENU_OPTIONS}
                controlsDisabled={menuControlsDisabled}
                hideInactiveChildren
                controller={controller}
              />
            </section>

            <RoleQuotaFields value={quota} onChange={setQuota} />
          </div>
          <DialogFooter className="shrink-0 pt-3">
            <Button variant="outlined" onClick={requestCloseEditDialog} disabled={isSaving} color="default">
              {t("cancel")}
            </Button>
            <Button onClick={submitRole} loading={isSaving} disabled={isSaving || menuControlsDisabled}>
              {t("save")}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
