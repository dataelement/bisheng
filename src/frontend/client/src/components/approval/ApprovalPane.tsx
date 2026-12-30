import { showApiError } from "~/api/request";
import { Button, EmptyStateIllustration, Skeleton, SkeletonGroup, StateView, Tabs, Tag } from "@bisheng/ui";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  decideApprovalTaskApi,
  getApprovalInstanceDetailApi,
  getMyApprovalTaskDetailApi,
  listMyApprovalRequestsApi,
  listMyApprovalTasksApi,
  revokeMenuAccessGrantApi,
  type ApprovalCenterTab,
  type ApprovalInstanceDetail,
  type ApprovalInstanceItem,
  type ApprovalTaskDetail,
  type ApprovalTaskItem,
  withdrawApprovalInstanceApi,
} from "~/api/approval";
import { useToastContext } from "~/Providers";
import { NotificationSeverity } from "~/common";
import { useLocalize } from "~/hooks";
import { cn } from "~/utils";
import { Dialog, DialogContent } from "../ui/Dialog";
import { ExpandableSearchField } from "../ui/ExpandableSearchField";
import { RequestDetailPanel, TaskDetailPanel } from "./ApprovalDetailPanels";
import { AppReviewView, type AppReviewTarget } from "./AppReviewView";
import {
  IN_PROGRESS_STATUSES,
  StatusBadge,
  formatTime,
  formatTitle,
  getId,
  type RequestsFilter,
  type TaskFilter,
} from "./approvalPresentation";

export interface ApprovalPaneProps {
  /** Whether the hosting dialog is open — drives the initial data load. */
  open: boolean;
  activeTab: Extract<ApprovalCenterTab, "my_tasks" | "my_requests">;
  target?: { taskId?: number | null; instanceId?: number | null };
  /** Compact (<768px) master-detail state, owned by the dialog shell. */
  compactView: "list" | "detail";
  setCompactView: (view: "list" | "detail") => void;
  /** Fired after any action that can change the pending-task count. */
  onPendingCountMaybeChanged?: () => void;
  /**
   * Rendered at the top of the LIST column, not above the whole pane — the detail
   * column then runs the full height of its container instead of starting below a
   * full-width header strip.
   */
  listHeader?: ReactNode;
}

export function ApprovalPane({
  open,
  activeTab,
  target,
  compactView,
  setCompactView,
  onPendingCountMaybeChanged,
  listHeader,
}: ApprovalPaneProps) {
  const localize = useLocalize();
  const { showToast } = useToastContext();

  const [taskFilter, setTaskFilter] = useState<TaskFilter>("pending_me");
  const [requestsFilter, setRequestsFilter] = useState<RequestsFilter>("in_progress");

  const [taskItems, setTaskItems] = useState<ApprovalTaskItem[]>([]);
  const [requestItems, setRequestItems] = useState<ApprovalInstanceItem[]>([]);
  const [selectedTaskId, setSelectedTaskId] = useState<number | null>(null);
  const [selectedInstanceId, setSelectedInstanceId] = useState<number | null>(null);
  const [taskDetail, setTaskDetail] = useState<ApprovalTaskDetail | null>(null);
  const [requestDetail, setRequestDetail] = useState<ApprovalInstanceDetail | null>(null);
  const [listError, setListError] = useState<unknown>(null);
  const [detailError, setDetailError] = useState<unknown>(null);
  const detailRequest = useRef(0);
  const listRequest = useRef(0);
  const [loadingList, setLoadingList] = useState(false);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [actionLoading, setActionLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [decisionComment, setDecisionComment] = useState("");
  const [withdrawDialogOpen, setWithdrawDialogOpen] = useState(false);
  const [withdrawReason, setWithdrawReason] = useState("");
  const [revokeDialogOpen, setRevokeDialogOpen] = useState(false);
  const [revokeReason, setRevokeReason] = useState("");
  /**
   * The review view (AC-25) is a second mode of this same surface, not a second
   * surface — design D14 option A, read on the approval center page: it
   * takes over both columns so the file tree and the code get the full content
   * panel, and Back restores the list with the selection intact. A route of
   * its own would need a permission guard and a return state for nothing.
   */
  const [reviewTarget, setReviewTarget] = useState<AppReviewTarget | null>(null);

  const filteredTaskItems = useMemo(() => {
    const byStatus = taskFilter === "pending_me"
      ? taskItems.filter((t) => t.status === "pending")
      : taskItems.filter((t) => t.status !== "pending");
    if (!searchQuery.trim()) return byStatus;
    const q = searchQuery.toLowerCase();
    return byStatus.filter((t) =>
      (t.business_name ?? "").toLowerCase().includes(q) ||
      (t.applicant_user_name ?? "").toLowerCase().includes(q) ||
      (t.applicant_department_name ?? "").toLowerCase().includes(q) ||
      (t.current_node_name ?? "").toLowerCase().includes(q),
    );
  }, [taskItems, taskFilter, searchQuery]);

  const filteredRequestItems = useMemo(() => {
    const byStatus = requestsFilter === "in_progress"
      ? requestItems.filter((i) => IN_PROGRESS_STATUSES.has(i.status ?? ""))
      : requestItems.filter((i) => !IN_PROGRESS_STATUSES.has(i.status ?? ""));
    if (!searchQuery.trim()) return byStatus;
    const q = searchQuery.toLowerCase();
    return byStatus.filter((i) =>
      (i.business_name ?? "").toLowerCase().includes(q) ||
      (i.applicant_user_name ?? "").toLowerCase().includes(q) ||
      (i.applicant_department_name ?? "").toLowerCase().includes(q) ||
      (i.current_node_name ?? "").toLowerCase().includes(q) ||
      (i.current_approver_names ?? "").toLowerCase().includes(q),
    );
  }, [requestItems, requestsFilter, searchQuery]);

  const toast = (ok: boolean) => showToast({
    message: localize(ok ? "com_approval_toast_success" : "com_approval_toast_failed"),
    severity: ok ? NotificationSeverity.SUCCESS : NotificationSeverity.INFO,
  });

  const loadDetail = async (id: number | null, kind: "task" | "request") => {
    const revision = ++detailRequest.current;
    setTaskDetail(null); setRequestDetail(null); setDetailError(null);
    setLoadingDetail(Boolean(id));
    if (!id) return;
    try {
      const detail = kind === "task" ? await getMyApprovalTaskDetailApi(id) : await getApprovalInstanceDetailApi(id);
      if (revision !== detailRequest.current) return;
      if (kind === "task") setTaskDetail(detail);
      else setRequestDetail(detail);
    } catch (error) {
      if (revision !== detailRequest.current) return;
      setDetailError(error);
      showApiError(error);
    } finally {
      if (revision === detailRequest.current) setLoadingDetail(false);
    }
  };

  const loadTasks = async (preferredId?: number | null, preferredInstanceId?: number | null) => {
    const revision = ++listRequest.current;
    ++detailRequest.current;
    setLoadingDetail(false);
    setLoadingList(true); setListError(null);
    try {
      const resp = await listMyApprovalTasksApi();
      if (revision !== listRequest.current) return;
      setTaskItems(resp.data);
      // Prefer the explicit task id; otherwise resolve the task from the notification's
      // instance id. Channel/space subscribe approval notifications only carry instance_id,
      // so without this fallback the jump would land on the first task instead of the right one.
      let resolvedTask: ApprovalTaskItem | null =
        preferredId ? resp.data.find((t) => getId(t, "task") === preferredId) ?? null : null;
      if (!resolvedTask && preferredInstanceId) {
        const matches = resp.data.filter((t) => t.instance_id === preferredInstanceId);
        resolvedTask = matches.find((t) => t.status === "pending") ?? matches[0] ?? null;
      }
      // Switch the sub-filter so the resolved task is actually visible in the left list.
      let targetFilter = taskFilter;
      if (resolvedTask) {
        targetFilter = resolvedTask.status === "pending" ? "pending_me" : "processed";
        if (targetFilter !== taskFilter) setTaskFilter(targetFilter);
      }
      const visibleItems = targetFilter === "pending_me"
        ? resp.data.filter((t) => t.status === "pending")
        : resp.data.filter((t) => t.status !== "pending");
      const nextId = resolvedTask ? getId(resolvedTask, "task")
        : preferredId || preferredInstanceId ? null : getId(visibleItems[0], "task");
      setSelectedTaskId(nextId);
      await loadDetail(nextId, "task");
    } catch (error) {
      if (revision !== listRequest.current) return;
      setListError(error); setTaskDetail(null); setRequestDetail(null);
      showApiError(error);
    } finally { if (revision === listRequest.current) setLoadingList(false); }
  };

  const loadRequests = async (preferredId?: number | null) => {
    const revision = ++listRequest.current;
    ++detailRequest.current;
    setLoadingDetail(false);
    setLoadingList(true); setListError(null);
    try {
      const resp = await listMyApprovalRequestsApi();
      if (revision !== listRequest.current) return;
      setRequestItems(resp.data);
      // If there's a preferred instance, derive the correct filter tab from its status so
      // the item is actually visible in the left panel (not hidden by the current filter).
      let targetFilter = requestsFilter;
      if (preferredId) {
        const prefItem = resp.data.find((i) => getId(i, "instance") === preferredId);
        if (prefItem) {
          const prefInProgress = IN_PROGRESS_STATUSES.has(prefItem.status ?? "");
          targetFilter = prefInProgress ? "in_progress" : "completed";
          if (targetFilter !== requestsFilter) setRequestsFilter(targetFilter);
        }
      }
      const visibleItems = targetFilter === "in_progress"
        ? resp.data.filter((i) => IN_PROGRESS_STATUSES.has(i.status ?? ""))
        : resp.data.filter((i) => !IN_PROGRESS_STATUSES.has(i.status ?? ""));
      const validPreferred = preferredId && resp.data.some((i) => getId(i, "instance") === preferredId) ? preferredId : null;
      const nextId = validPreferred ?? preferredId ?? getId(visibleItems[0], "instance");
      setSelectedInstanceId(nextId);
      await loadDetail(nextId, "request");
    } catch (error) {
      if (revision !== listRequest.current) return;
      setListError(error); setTaskDetail(null); setRequestDetail(null);
      showApiError(error);
    } finally { if (revision === listRequest.current) setLoadingList(false); }
  };

  useEffect(() => {
    if (!open) return;
    setSelectedTaskId(target?.taskId ?? null);
    setSelectedInstanceId(target?.instanceId ?? null);
    setSearchQuery("");
    setReviewTarget(null);
    // Deep-links (from a notification) open straight to the detail; otherwise land on the list.
    setCompactView(target?.taskId || target?.instanceId ? "detail" : "list");
    // setCompactView is owned by the shell and stable; excluding it keeps this to a mount/deep-link reset.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, target?.instanceId, target?.taskId]);

  // Switching the nav section clears the search box so the new list starts
  // unfiltered, and closes the review view — its release belongs to the
  // request that was open, not to whatever the other list shows.
  useEffect(() => {
    setSearchQuery("");
    setReviewTarget(null);
  }, [activeTab]);

  useEffect(() => {
    if (!open) return;
    if (activeTab === "my_tasks") void loadTasks(target?.taskId ?? null, target?.instanceId ?? null);
    else void loadRequests(target?.instanceId ?? null);
    // loadTasks/loadRequests are re-created every render; listing them would refetch on each
    // keystroke. The load is intentionally keyed on "which list is being shown".
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, activeTab, target?.taskId, target?.instanceId]);

  // Auto-select first visible item when sub-filter changes
  const autoSelectTask = (items: ApprovalTaskItem[]) => {
    const first = getId(items[0], "task");
    setSelectedTaskId(first);
    void loadDetail(first, "task");
  };
  const autoSelectRequest = (items: ApprovalInstanceItem[]) => {
    const first = getId(items[0], "instance");
    setSelectedInstanceId(first);
    void loadDetail(first, "request");
  };

  const openTask = async (id: number) => {
    setSelectedTaskId(id); setLoadingDetail(true); setDecisionComment(""); setCompactView("detail");
    await loadDetail(id, "task");
  };
  const openRequest = async (id: number) => {
    setSelectedInstanceId(id); setLoadingDetail(true); setCompactView("detail");
    await loadDetail(id, "request");
  };

  const runTaskDecision = async (action: "approve" | "reject") => {
    if (!selectedTaskId || !taskDetail || getId(taskDetail, "task") !== selectedTaskId || loadingDetail || detailError) return;
    const comment = decisionComment.trim();
    // A rejection must say why; approving without a comment stays allowed.
    if (action === "reject" && !comment) {
      showToast({ message: localize("com_approval_reject_reason_required"), severity: NotificationSeverity.WARNING });
      return;
    }
    setActionLoading(true);
    try {
      await decideApprovalTaskApi(selectedTaskId, { action, comment: comment || undefined });
      setDecisionComment("");
      await loadTasks(selectedTaskId);
      onPendingCountMaybeChanged?.();
      toast(true);
    }
    catch (error) { showApiError(error); } finally { setActionLoading(false); }
  };
  const runWithdraw = () => {
    setWithdrawReason("");
    setWithdrawDialogOpen(true);
  };
  const confirmWithdraw = async () => {
    if (!selectedInstanceId) return;
    setActionLoading(true);
    try {
      await withdrawApprovalInstanceApi(selectedInstanceId, { reason: withdrawReason.trim() || undefined });
      setWithdrawDialogOpen(false);
      toast(true);
      await loadRequests(selectedInstanceId);
      onPendingCountMaybeChanged?.();
    } catch (error) { showApiError(error); } finally { setActionLoading(false); }
  };
  const runRevokeGrant = () => {
    if (!taskDetail?.instance_id) return;
    setRevokeReason("");
    setRevokeDialogOpen(true);
  };
  const confirmRevokeGrant = async () => {
    const instanceId = taskDetail?.instance_id;
    if (!instanceId) return;
    const reason = revokeReason.trim();
    if (!reason) {
      showToast({
        message: localize("com_approval_revoke_reason_required"),
        severity: NotificationSeverity.WARNING,
      });
      return;
    }
    setActionLoading(true);
    try {
      await revokeMenuAccessGrantApi(instanceId, { reason });
      setRevokeDialogOpen(false);
      await loadTasks(selectedTaskId);
      onPendingCountMaybeChanged?.();
      toast(true);
    }
    catch (error) { showApiError(error); } finally { setActionLoading(false); }
  };

  const isTaskPending = !loadingDetail && !loadingList && !detailError && !listError && activeTab === "my_tasks" && taskDetail?.status === "pending";
  const isInstancePending = !loadingDetail && !loadingList && !detailError && !listError && activeTab === "my_requests" && requestDetail?.status === "pending";
  // Only the approver (my_tasks) can revoke a granted menu permission, and only if not already revoked
  const canRevoke =
    activeTab === "my_tasks" &&
    String(taskDetail?.scenario_code ?? "").toLowerCase() === "menu_access_request" &&
    ["approved", "executed"].includes(String(taskDetail?.instance_status ?? "").toLowerCase()) &&
    !taskDetail?.grant_revoked;

  if (reviewTarget) {
    return (
      <div className="col-span-full flex min-h-0 flex-col bg-white">
        <AppReviewView
          target={reviewTarget}
          localize={localize}
          onBack={() => setReviewTarget(null)}
        />
      </div>
    );
  }

  return (
    <>
            {/* Left list — hidden in compact detail view */}
            <div className={cn("flex min-h-0 flex-col border-r border-fill-2 bg-white", compactView === "detail" && "hidden md:flex")}>
              {listHeader}
              {/* Pending/processed tasks and active/completed requests use shared Tabs (line type, ink
                  variant: the surrounding column already draws its own edges, so no
                  divider, and an accent here would fight the status badges in the list). */}
              <div className="px-3 pt-3 pb-2">
                <Tabs
                  size="medium"
                  variant="neutral"
                  divider={false}
                  items={
                    activeTab === "my_tasks"
                      ? [
                          { key: "pending_me", testId: "approval-filter-pending", label: localize("com_approval_task_filter_pending") },
                          { key: "processed", testId: "approval-filter-processed", label: localize("com_approval_task_filter_processed") },
                        ]
                      : [
                          { key: "in_progress", testId: "approval-filter-in-progress", label: localize("com_approval_status_pending") },
                          { key: "completed", testId: "approval-filter-completed", label: localize("com_approval_tab_completed") },
                        ]
                  }
                  activeKey={activeTab === "my_tasks" ? taskFilter : requestsFilter}
                  onChange={(key) => {
                    if (activeTab === "my_tasks") {
                      setTaskFilter(key as TaskFilter);
                      autoSelectTask(taskItems.filter((item) => key === "pending_me" ? item.status === "pending" : item.status !== "pending"));
                    } else {
                      setRequestsFilter(key as RequestsFilter);
                      autoSelectRequest(requestItems.filter((item) => key === "in_progress" ? IN_PROGRESS_STATUSES.has(item.status ?? "") : !IN_PROGRESS_STATUSES.has(item.status ?? "")));
                    }
                  }}
                />
              </div>

              {/* Search box — reuse the app-center search field style (always expanded + clear button) */}
              <div className="px-3 pb-2 pt-1">
                <ExpandableSearchField
                  alwaysExpanded
                  showClearButton
                  value={searchQuery}
                  onChange={setSearchQuery}
                  placeholder={localize("com_approval_search_placeholder")}
                  expandedWidthClassName="w-full"
                />
              </div>

              {loadingList ? (
                <SkeletonGroup label={localize("com_approval_loading")} local className="flex flex-col gap-2 px-3 pb-3">
                  {Array.from({ length: 4 }, (_, index) => (
                    <div key={index} className="mt-2 rounded-lg border border-transparent bg-white px-4 py-3">
                      <div className="flex items-start justify-between gap-2">
                        <Skeleton width="58%" height={14} />
                        <Skeleton width={52} height={18} radius={4} />
                      </div>
                      <div className="mt-2 flex items-center justify-between gap-2">
                        <Skeleton width="42%" height={10} />
                        <Skeleton width={64} height={10} />
                      </div>
                    </div>
                  ))}
                </SkeletonGroup>
              ) : listError ? (
                <div role="alert">
                  {listError instanceof Error ? listError.message : localize('com_ui_error')}
                  <Button variant="outlined" onClick={() => void (activeTab === "my_tasks" ? loadTasks() : loadRequests())}>{localize('com_ui_retry')}</Button>
                </div>
              ) : (
                <div className="scrollbar-os min-h-0 flex-1 overflow-y-auto px-3 pb-3">
                  {(activeTab === "my_tasks" ? filteredTaskItems : filteredRequestItems).length === 0 ? (
                    <StateView size="panel" title={localize("com_approval_empty_list")} />
                  ) : activeTab === "my_tasks"
                    ? filteredTaskItems.map((item) => {
                        const id = getId(item, "task");
                        return (
                          <button key={`t-${id}`} type="button" data-testid="approval-task-item" data-status={item.status}
                            className={cn("mt-2 w-full rounded-lg border px-4 py-3 text-left transition-colors",
                              selectedTaskId === id ? "border-transparent bg-fill-2" : "border-transparent bg-white hover:bg-fill-1")}
                            onClick={() => id && openTask(id)}>
                            <div className="flex items-start justify-between gap-2">
                              <span className={cn("line-clamp-1 text-[14px] text-text-primary", selectedTaskId === id ? "font-medium" : "font-normal")}>{formatTitle(item.scenario_code, item.business_name, localize)}</span>
                              <div className="flex shrink-0 items-center gap-1">
                                {item.grant_revoked && (
                                  <Tag size="small" className="shrink-0 whitespace-nowrap">
                                    {localize("com_approval_grant_revoked")}
                                  </Tag>
                                )}
                                <StatusBadge status={item.status} instanceStatus={item.instance_status} scope="task" localize={localize} />
                              </div>
                            </div>
                            <div className={cn("mt-1.5 flex items-center justify-between text-[12px]", selectedTaskId === id ? "text-text-3" : "text-text-4")}>
                              <span>{item.applicant_user_name}{item.applicant_department_name ? ` · ${item.applicant_department_name}` : ""}</span>
                              <span>{formatTime(item.create_time)}</span>
                            </div>
                          </button>
                        );
                      })
                    : filteredRequestItems.map((item) => {
                        const id = getId(item, "instance");
                        return (
                          <button key={`r-${id}`} type="button" data-testid="approval-request-item" data-status={item.status}
                            className={cn("mt-2 w-full rounded-lg border px-4 py-3 text-left transition-colors",
                              selectedInstanceId === id ? "border-transparent bg-fill-2" : "border-transparent bg-white hover:bg-fill-1")}
                            onClick={() => id && openRequest(id)}>
                            <div className="flex items-start justify-between gap-2">
                              <span className={cn("line-clamp-1 text-[14px] text-text-primary", selectedInstanceId === id ? "font-medium" : "font-normal")}>{formatTitle(item.scenario_code, item.business_name, localize)}</span>
                              <div className="flex shrink-0 items-center gap-1">
                                {item.grant_revoked && (
                                  <Tag size="small" className="shrink-0 whitespace-nowrap">
                                    {localize("com_approval_grant_revoked")}
                                  </Tag>
                                )}
                                <StatusBadge status={item.status} scope="instance" localize={localize} />
                              </div>
                            </div>
                            {(item.current_node_name || item.current_approver_names) && (
                              <div className="mt-1.5 flex flex-wrap gap-x-3 text-[12px] text-text-3">
                                {item.current_node_name && <span>{localize("com_approval_current_node_label")}：{item.current_node_name}</span>}
                                {item.current_approver_names && <span>{localize("com_approval_approver_label")}：{item.current_approver_names}</span>}
                              </div>
                            )}
                          </button>
                        );
                      })}
                </div>
              )}
            </div>

            {/* Right detail — hidden in compact list view (back control lives in the header) */}
            <div className={cn("flex min-h-0 flex-col", compactView === "list" && "hidden md:flex")}>
              <div className="scrollbar-os min-h-0 flex-1 overflow-y-auto px-5 pb-3">
                {loadingDetail ? (
                  <SkeletonGroup label={localize("com_approval_loading")} local className="flex h-full flex-col gap-4 py-2 pt-4">
                    <Skeleton width="64%" height={22} />
                    <div className="grid grid-cols-2 gap-3">
                      <Skeleton width="100%" height={14} />
                      <Skeleton width="82%" height={14} />
                      <Skeleton width="90%" height={14} />
                      <Skeleton width="70%" height={14} />
                    </div>
                    <Skeleton width="100%" height={180} radius={8} />
                  </SkeletonGroup>
                ) : detailError ? (
                  <div role="alert">
                    {detailError instanceof Error ? detailError.message : localize('com_ui_error')}
                    <Button variant="outlined" onClick={() => void loadDetail(activeTab === "my_tasks" ? selectedTaskId : selectedInstanceId, activeTab === "my_tasks" ? "task" : "request")}>{localize('com_ui_retry')}</Button>
                  </div>
                ) : activeTab === "my_tasks" && taskDetail ? (
                  <TaskDetailPanel detail={taskDetail} localize={localize} onBack={() => setCompactView("list")} onOpenReview={setReviewTarget} onRefresh={() => void loadDetail(selectedTaskId, 'task')} />
                ) : activeTab === "my_requests" && requestDetail ? (
                  <RequestDetailPanel detail={requestDetail} localize={localize} onBack={() => setCompactView("list")} onOpenReview={setReviewTarget} onRefresh={() => void loadDetail(selectedInstanceId, 'request')} />
                ) : (
                  <StateView image={<EmptyStateIllustration />} title={localize("com_approval_empty_detail")} />
                )}
              </div>

              {/* Fixed footer buttons */}
              {(isTaskPending || isInstancePending || canRevoke) && (
                <div className="flex flex-col gap-4 border-t border-fill-2 px-5 py-4">
                  {isTaskPending && (
                    <textarea
                      value={decisionComment}
                      onChange={(e) => setDecisionComment(e.target.value)}
                      placeholder={localize("com_approval_decision_comment_placeholder")}
                      rows={2}
                      className="w-full resize-none rounded-lg border border-border-base px-3 py-2 text-[13px] text-text-primary placeholder:text-text-4 outline-none transition-[border-color,box-shadow] focus:border-[#DDDDDD] focus:shadow-[0_0_0_2px_#F1F5F9]"
                    />
                  )}
                  <div className="flex items-center justify-end gap-3">
                  {isTaskPending && (
                    <>
                      <button type="button" disabled={actionLoading || !decisionComment.trim()} data-testid="approval-reject"
                        className="inline-flex h-8 flex-1 items-center justify-center rounded-md border border-[#f53f3f] px-4 text-[14px] font-normal text-[#f53f3f] hover:bg-[#fff2f0] disabled:opacity-60 md:flex-none"
                        onClick={() => runTaskDecision("reject")}>
                        {localize("com_approval_action_reject")}
                      </button>
                      <button type="button" disabled={actionLoading} data-testid="approval-approve"
                        className="inline-flex h-8 flex-1 items-center justify-center rounded-md bg-blue-500 px-4 text-[14px] font-normal text-white hover:bg-blue-600 disabled:opacity-60 md:flex-none btn-brand-primary"
                        onClick={() => runTaskDecision("approve")}>
                        {localize("com_approval_action_approve")}
                      </button>
                    </>
                  )}
                  {isInstancePending && (
                    <button type="button" disabled={actionLoading}
                      className="inline-flex h-8 flex-1 items-center justify-center rounded-md border border-blue-500 px-4 text-[14px] font-normal text-blue-500 hover:bg-blue-500/[0.06] disabled:opacity-60 md:flex-none"
                      onClick={runWithdraw}>
                      {localize("com_approval_action_withdraw")}
                    </button>
                  )}
                  {canRevoke && (
                    <button type="button" disabled={actionLoading}
                      className="inline-flex h-8 flex-1 items-center justify-center rounded-md border border-[#ff7d00] px-4 text-[14px] font-normal text-[#ff7d00] hover:bg-[#fff7e8] disabled:opacity-60 md:flex-none"
                      onClick={runRevokeGrant}>
                      {localize("com_approval_action_revoke_grant")}
                    </button>
                  )}
                  </div>
                </div>
              )}
            </div>
      <Dialog open={revokeDialogOpen} onOpenChange={setRevokeDialogOpen}>
        <DialogContent close={false} overlayClassName="z-[150]" className="z-[200] max-w-[400px] rounded-lg">
          <div className="text-[16px] font-semibold text-text-primary">{localize("com_approval_revoke_dialog_title")}</div>
          <textarea
            rows={4}
            value={revokeReason}
            onChange={(e) => setRevokeReason(e.target.value)}
            maxLength={500}
            placeholder={localize("com_approval_revoke_reason_placeholder")}
            className="mt-2 w-full resize-none rounded-lg border border-border-base px-3 py-2 text-[14px] text-text-primary placeholder:text-text-4 outline-none focus:border-blue-500"
          />
          <div className="mt-4 flex justify-end gap-3">
            <button type="button"
              className="rounded-lg border border-border-base px-4 py-2 text-[14px] text-text-2 hover:bg-fill-1"
              onClick={() => setRevokeDialogOpen(false)}>
              {localize("com_ui_cancel")}
            </button>
            <button type="button"
              disabled={!revokeReason.trim()}
              className="rounded-lg border border-[#ff7d00] px-4 py-2 text-[14px] text-[#ff7d00] hover:bg-[#fff7e8] disabled:opacity-60"
              onClick={confirmRevokeGrant}>
              {localize("com_approval_action_revoke_grant")}
            </button>
          </div>
        </DialogContent>
      </Dialog>
      <Dialog open={withdrawDialogOpen} onOpenChange={setWithdrawDialogOpen}>
        <DialogContent close={false} overlayClassName="z-[150]" className="z-[200] max-w-[400px] rounded-lg">
          <div className="text-[16px] font-semibold text-text-primary">{localize("com_approval_withdraw_dialog_title")}</div>
          <textarea
            rows={4}
            value={withdrawReason}
            onChange={(e) => setWithdrawReason(e.target.value)}
            maxLength={500}
            placeholder={localize("com_approval_withdraw_reason_placeholder")}
            className="mt-2 w-full resize-none rounded-lg border border-border-base px-3 py-2 text-[14px] text-text-primary placeholder:text-text-4 outline-none focus:border-blue-500"
          />
          <div className="mt-4 flex justify-end gap-3">
            <button type="button"
              className="rounded-lg border border-border-base px-4 py-2 text-[14px] text-text-2 hover:bg-fill-1"
              onClick={() => setWithdrawDialogOpen(false)}>
              {localize("com_ui_cancel")}
            </button>
            <button type="button"
              className="rounded-lg border border-blue-500 px-4 py-2 text-[14px] text-blue-500 hover:bg-blue-500/[0.06]"
              onClick={confirmWithdraw}>
              {localize("com_approval_action_withdraw")}
            </button>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
