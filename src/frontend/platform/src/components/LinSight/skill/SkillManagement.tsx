import { TableSkeletonRows } from "@/components/bs-ui/table/TableSkeletonRows";
import { Pagination, Button, SearchInput, Select, Tooltip, notification, toast } from "@bisheng/ui";
// F035 (PRD §4.5): tenant custom skill management section, mounted in the
// merged Daily tab of Build / Workbench Config (replaces the legacy SOP manual library).
// List shows display_name only — the skill ID stays detail-level; no
// migration-source badge (FR-5.1).
import { PermissionDialog } from "@/components/bs-comp/permission/PermissionDialog";
import { hasResourceAction, useResourceActions } from "@/components/bs-comp/permission/useResourceActions";
import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";

import { usePaginationLocale } from "@/hooks/usePaginationLocale";
import { Switch } from "@bisheng/ui";
import { useQueryClient } from "@tanstack/react-query";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/bs-ui/table";

import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { SkillBrief, SkillDetail, skillApi } from "@/controllers/API/linsight";
import { ToolUsageHelp, ToolUsageSelect, toolUsageOf, type ToolUsage } from "@/components/LinSight/ToolUsageSelect";
import { assistantRuntimeSkillsQueryKey } from "@/controllers/API/assistantRuntime";
import { showApiError } from "@/controllers/request";
import { Sparkles } from "lucide-react";
import { Outlined } from "bisheng-icons";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { SkillDetailSheet } from "./SkillDetailSheet";
import { SkillFormDrawer } from "./SkillFormDrawer";
import { SkillUploadDialog } from "./SkillUploadDialog";

const ChevronRight = Outlined.Right,
  Plus = Outlined.Plus,
  Upload = Outlined.Upload;

const PAGE_SIZE = 10;

interface SkillManagementProps {
  scopeVersion?: number;
}

export function SkillManagement({ scopeVersion = 0 }: SkillManagementProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const paginationLocale = usePaginationLocale();
  const [skills, setSkills] = useState<SkillBrief[]>([]);
  const [permissionSkill, setPermissionSkill] = useState<SkillBrief | null>(null);
  const { actions } = useResourceActions(
    "linsight_skill",
    skills.map((skill) => String(skill.id)),
    ["manage_permission"],
  );
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [keyword, setKeyword] = useState("");
  const [statusFilter, setStatusFilter] = useState<"all" | "enabled" | "disabled">("all");
  const selectLabels = useSelectLabels();
  const [loading, setLoading] = useState(true);

  const [uploadOpen, setUploadOpen] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<SkillDetail | null>(null);
  const [detail, setDetail] = useState<SkillDetail | null>(null);

  const listRequest = useRef(0);
  const loadSkills = useCallback((targetPage: number, kw: string, status: typeof statusFilter) => {
    const request = ++listRequest.current;
    setLoading(true);
    skillApi
      .getSkillList({
        keyword: kw || undefined,
        enabled: status === "all" ? undefined : status === "enabled",
        page: targetPage,
        page_size: PAGE_SIZE,
      })
      .then((res) => {
        if (request !== listRequest.current) return;
        setSkills(res.data);
        setTotal(res.total);
      })
      .catch(error => { if (request === listRequest.current) showApiError(error); })
      .finally(() => { if (request === listRequest.current) setLoading(false); });
  }, []);

  useEffect(() => {
    loadSkills(page, keyword, statusFilter);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- keyword is applied via handleSearch
  }, [page, statusFilter, scopeVersion]);

  const refresh = () => loadSkills(page, keyword, statusFilter);

  const searchTimerRef = useRef<ReturnType<typeof setTimeout>>();
  const handleSearch = (value: string) => {
    setKeyword(value);
    clearTimeout(searchTimerRef.current);
    searchTimerRef.current = setTimeout(() => {
      setPage(1);
      loadSkills(1, value, statusFilter);
    }, 300);
  };

  const [saving, setSaving] = useState<Set<number>>(new Set());
  const patchRow = (id: number, changes: Partial<SkillBrief>) =>
    setSkills((prev) => prev.map((row) => row.id === id ? { ...row, ...changes } : row));
  const finishSaving = (id: number) =>
    setSaving((prev) => {
      const next = new Set(prev);
      next.delete(id);
      return next;
    });

  const handleToggle = async (skill: SkillBrief, field: "enabled" | "recommended", value: boolean) => {
    if (saving.has(skill.id)) return;
    setSaving((prev) => new Set(prev).add(skill.id));
    const clears = field === "enabled" && !value;
    patchRow(skill.id, { [field]: value, ...(clears && { recommended: false }) });
    try {
      const result = await ({
        enabled: skillApi.setSkillStatus,
        recommended: skillApi.setSkillRecommended,
      })[field](skill.name, value);
      const message = {
        enabled: value ? "skillManage.enabledToast" : "skillManage.disabledToast",
        recommended: "skillManage.recommendationSaved",
      }[field];
      const cleared = result && "recommendation_cleared" in result && result.recommendation_cleared;
      notification.open({ type: "success", description: String(t(cleared ? "skillManage.recommendationCleared" : message)) });
    } catch (error) {
      patchRow(skill.id, { [field]: skill[field], recommended: skill.recommended });
      showApiError(error);
    } finally {
      finishSaving(skill.id);
    }
  };

  // Saved at once; switching to "always on" drops the recommendation right away.
  const handleUsageChange = async (skill: SkillBrief, usage: ToolUsage) => {
    if (saving.has(skill.id)) return;
    setSaving((prev) => new Set(prev).add(skill.id));
    patchRow(skill.id, {
      usage_mode: usage,
      default_checked: usage === "default",
      auto_enabled: usage === "auto",
      ...(usage === "auto" && { recommended: false }),
    });
    try {
      const result = await skillApi.setSkillUsageMode(skill.name, usage);
      patchRow(skill.id, {
        usage_mode: result.usage_mode ?? usage,
        default_checked: result.default_checked,
        auto_enabled: result.auto_enabled,
      });
      toast.show({
        type: "success",
        message: String(result.recommendation_cleared
          ? t("capabilityUsage.savedRecommendationCleared")
          : t("capabilityUsage.saved", { mode: t(`capabilityUsage.${result.usage_mode ?? usage}`) })),
      });
    } catch (error) {
      patchRow(skill.id, {
        usage_mode: skill.usage_mode,
        default_checked: skill.default_checked,
        auto_enabled: skill.auto_enabled,
        recommended: skill.recommended,
      });
      showApiError(error);
    } finally {
      finishSaving(skill.id);
    }
  };

  const handleDelete = (skill: SkillBrief) => {
    bsConfirm({
      desc: t("skillManage.deleteConfirm", { name: skill.display_name }),
      okTxt: t("skillManage.deleteAction"),
      onOk(next) {
        return skillApi.deleteSkill(skill.name).then(() => {
          void queryClient.invalidateQueries({ queryKey: assistantRuntimeSkillsQueryKey });
          notification.open({ type: "success", description: String(t("skillManage.deleted") ?? "") });
          refresh();
          next();
        });
      },
    });
  };

  const openDetail = (skill: SkillBrief) => {
    skillApi.getSkillDetail(skill.name).then(setDetail).catch(showApiError);
  };

  // From the detail sheet: close it first, then open the next overlay once the
  // exit animation finishes — stacking two Radix modals traps focus/clicks.
  const handleEditFromDetail = (d: SkillDetail) => {
    setDetail(null);
    setTimeout(() => {
      setEditing(d);
      setFormOpen(true);
    }, 200);
  };

  const handleDeleteFromDetail = (d: SkillDetail) => {
    setDetail(null);
    setTimeout(() => handleDelete(d), 200);
  };

  const handleCreate = () => {
    setEditing(null);
    setFormOpen(true);
  };

  const emptyHint = keyword || statusFilter !== "all" ? t("skillManage.noMatch") : t("skillManage.empty");

  return (
    <div className="mb-6">
      <div className="flex items-center gap-2 mb-3">
        <p className="text-lg font-bold">{t("skillManage.title")}</p>
        <span className="text-sm text-muted-foreground">{t("skillManage.catalogHint")}</span>
      </div>
      <div className="flex items-center gap-2 mb-3">
        <SearchInput
          placeholder={t("skillManage.searchPlaceholder")}
          onChange={(e) => handleSearch(e.target.value)}
          className={"w-64"}
        />
        <Select
          {...selectLabels}
          aria-label={t("skillManage.columns.status")}
          className="w-28"
          options={[
            { value: "all", label: t("skillManage.statusAll") },
            { value: "enabled", label: t("skillManage.statusEnabled") },
            { value: "disabled", label: t("skillManage.statusDisabled") },
          ]}
          value={statusFilter}
          onChange={(v) => {
            if (v == null || v === statusFilter) return;
            setStatusFilter(v as typeof statusFilter);
            setPage(1);
          }}
        />
        <div className="ml-auto flex gap-2">
          <Button variant="outlined" onClick={() => setUploadOpen(true)} color="default">
            <Upload className="size-4 mr-1.5" />
            {t("skillManage.upload")}
          </Button>
          <Button onClick={handleCreate}>
            <Plus className="size-4 mr-1.5" />
            {t("skillManage.create")}
          </Button>
        </div>
      </div>
      <div className="border rounded-md">
        {/* table-fixed: honor column widths so the description truncates instead of
                    widening the table and triggering a horizontal scrollbar */}
        <Table className="table-fixed">
          <TableHeader>
            <TableRow>
              <TableHead className="w-56">{t("skillManage.columns.displayName")}</TableHead>
              <TableHead>{t("skillManage.columns.description")}</TableHead>
              <TableHead className="w-24">{t("skillManage.columns.status")}</TableHead>
              <TableHead className="w-28">{t("skillManage.recommended")}</TableHead>
              <TableHead className="w-36">
                <Tooltip content={<ToolUsageHelp kind="skill" />} contentClassName="max-w-[340px]">
                  <span className="cursor-help border-b border-dashed border-current">
                    {t("capabilityUsage.title")}
                  </span>
                </Tooltip>
              </TableHead>
              <TableHead className="w-40">{t("skillManage.columns.updateTime")}</TableHead>
              <TableHead className="w-24">{t("permission:dialog.tabGrant")}</TableHead>
              <TableHead className="w-8" />
            </TableRow>
          </TableHeader>
          <TableBody aria-busy={loading}>
            {loading && !skills.length && <TableSkeletonRows widths={["68%", "76%", 36, 36, 36, 108, null, null]} />}
            {skills.length === 0 && !loading && (
              <TableRow>
                <TableCell colSpan={8} className="text-center text-muted-foreground py-10">
                  {emptyHint}
                </TableCell>
              </TableRow>
            )}
            {skills.map((skill) => (
              <TableRow
                key={skill.id}
                className="group cursor-pointer hover:bg-primary/5"
                onClick={() => openDetail(skill)}
              >
                <TableCell className="font-medium">
                  <div className="flex items-center gap-3 min-w-0">
                    <div className="size-[34px] shrink-0 rounded-[9px] grid place-items-center text-primary bg-gradient-to-br from-[#EEF2FF] to-[#E2EAFF]">
                      <Sparkles className="size-[17px]" />
                    </div>
                    <span className="truncate min-w-0">{skill.display_name}</span>
                  </div>
                </TableCell>
                <TableCell className="truncate" title={skill.description}>
                  {skill.description}
                </TableCell>
                {/* Quick toggle stays inline; stop the click from opening the detail sheet */}
                <TableCell onClick={(e) => e.stopPropagation()}>
                  <Switch
                    checked={skill.enabled}
                    disabled={saving.has(skill.id)}
                    onCheckedChange={(checked) => handleToggle(skill, "enabled", checked)}
                  />
                </TableCell>
                <TableCell onClick={(e) => e.stopPropagation()}>
                  <Tooltip
                    disabled={!!skill.enabled && !skill.auto_enabled}
                    content={t(!skill.enabled ? "skillManage.autoEnabledNeedsEnable" : "skillManage.recommendationNeedsManual")}
                  >
                    <span className="inline-flex">
                      <Switch
                        checked={!!skill.recommended}
                        disabled={!skill.enabled || !!skill.auto_enabled || saving.has(skill.id)}
                        aria-label={t("skillManage.recommended")}
                        onCheckedChange={(checked) => handleToggle(skill, "recommended", checked)}
                      />
                    </span>
                  </Tooltip>
                </TableCell>
                {/* Only changeable while the skill is enabled; a disabled skill explains why. */}
                <TableCell
                  onClick={(e) => e.stopPropagation()}
                  aria-busy={saving.has(skill.id) || undefined}
                  title={skill.enabled ? undefined : t("skillManage.autoEnabledNeedsEnable")}
                >
                  <ToolUsageSelect
                    value={skill.usage_mode ?? toolUsageOf(skill)}
                    toolName={skill.display_name}
                    disabled={!skill.enabled}
                    readOnly={saving.has(skill.id)}
                    reason={skill.enabled ? undefined : t("skillManage.autoEnabledNeedsEnable")}
                    onChange={(usage) => handleUsageChange(skill, usage)}
                  />
                </TableCell>
                <TableCell className="text-muted-foreground text-xs">
                  {(skill.update_time ?? skill.create_time)?.replace("T", " ").slice(0, 16) ?? "--"}
                </TableCell>
                <TableCell onClick={(event) => event.stopPropagation()}>
                  {hasResourceAction(actions, skill.id, "manage_permission") && (
                    <Button variant="text" color="default" size="small" onClick={() => setPermissionSkill(skill)}>
                      {t("permission:dialog.tabGrant")}
                    </Button>
                  )}
                </TableCell>
                {/* Keep the hover cue within the table's scrollable width. */}
                <TableCell className="text-[#C4C9D4] transition-colors duration-150 group-hover:text-primary">
                  <ChevronRight className="size-4" />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      <Pagination
        locale={paginationLocale}
        className="mt-2"
        current={page}
        pageSize={PAGE_SIZE}
        total={total}
        showTotal
        onChange={(p) => setPage(p)}
      />
      {permissionSkill && (
        <PermissionDialog
          open
          onOpenChange={(open) => {
            if (!open) setPermissionSkill(null);
          }}
          resourceType="linsight_skill"
          resourceId={String(permissionSkill.id)}
          resourceName={permissionSkill.display_name}
          allowAllMembers
        />
      )}
      <SkillUploadDialog open={uploadOpen} onOpenChange={setUploadOpen} onUploaded={refresh} />
      <SkillFormDrawer open={formOpen} editing={editing} onOpenChange={setFormOpen} onSaved={refresh} />
      <SkillDetailSheet
        detail={detail}
        onOpenChange={(open) => !open && setDetail(null)}
        onEdit={handleEditFromDetail}
        onDelete={handleDeleteFromDetail}
      />
    </div>
  );
}
