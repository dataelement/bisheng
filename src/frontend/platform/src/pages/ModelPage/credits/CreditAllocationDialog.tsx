import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";
import { PermissionSubjectTabs } from "@/components/bs-comp/permission/PermissionSubjectLayout";
import { SubjectSearchDepartment } from "@/components/bs-comp/permission/SubjectSearchDepartment";
import { SubjectSearchUser } from "@/components/bs-comp/permission/SubjectSearchUser";
import { SubjectSearchUserGroup } from "@/components/bs-comp/permission/SubjectSearchUserGroup";
import type { SelectedSubject, SubjectType } from "@/components/bs-comp/permission/types";
import { saveCreditRule, type CreditRule, type PolicySubject, type PolicySubjectOption } from "@/controllers/API/dshUnified";
import { getUsersApi } from "@/controllers/API/user";
import { modelDepartmentSource, modelSubjectKinds, toModelSubject } from "@/pages/ModelPage/manage/dsh/modelPermissionSubjects";
import { MAX_MONTHLY_CREDITS, isValidMonthlyCredits } from "@/utils/dshCreditAmount";
import { getDshRequestErrorKey } from "@/utils/dshRequestError";
import { Button, Input, Modal, toast } from "@bisheng/ui";
import { useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { CreditRulePreview } from "./CreditRulePreview";

/** A new allocation starts from the current view; editing fixes the subject to the rule. */
export type AllocationTarget = { kind: PolicySubject["kind"]; rule?: CreditRule };
type Failure = { name: string; message: string };

const TYPE_OF: Record<PolicySubject["kind"], SubjectType> = { USER: "user", DEPARTMENT: "department", GROUP: "user_group" };
const DEFAULT_CREDITS = "500";

export function CreditAllocationDialog({ target, rules, options, onSaved, onClose }: {
    target: AllocationTarget
    rules: CreditRule[]
    options: PolicySubjectOption[]
    onSaved: () => void
    onClose: () => void
}) {
    const { t } = useTranslation();
    const permission = (key: string) => t(key, { ns: "permission" });
    const hintId = useId();
    const editing = target.rule;
    const [tab, setTab] = useState<SubjectType>(TYPE_OF[target.kind]);
    const [selection, setSelection] = useState<SelectedSubject[]>([]);
    const [credits, setCredits] = useState(editing?.monthly_credits ?? DEFAULT_CREDITS);
    const [pending, setPending] = useState(false);
    const [failures, setFailures] = useState<Failure[]>([]);
    const source = useMemo(() => modelDepartmentSource(options, "credits"), [options]);
    const validCredits = isValidMonthlyCredits(credits);
    const dirty = editing ? credits !== editing.monthly_credits : selection.length > 0 || credits !== DEFAULT_CREDITS;
    // An object that already has an allocation is edited from its row, not added twice (AC-20).
    const allocated = (type: SubjectType) => rules.filter(rule => rule.subject_type === modelSubjectKinds[type]).map(rule => rule.subject_id);
    const previewUser = editing?.subject_type === "USER" ? editing.subject_id
        : selection.length === 1 && selection[0].type === "user" ? selection[0].id : null;
    const searchLabel = (type: SubjectType) =>
        t({ user: "dsh.unified.searchUser", department: "dsh.unified.searchDepartment", user_group: "dsh.unified.searchGroup" }[type]);

    const errorText = (reason: unknown, kind: PolicySubject["kind"]) => {
        const key = getDshRequestErrorKey(reason);
        if (kind === "GROUP" && key === "api_errors:26101") return t("dsh.creditsPage.groupInvalid");
        return t(key ?? "dsh.unavailable");
    };
    const save = async () => {
        if (pending || !validCredits || (!editing && !selection.length)) return;
        setPending(true);
        setFailures([]);
        const targets: { subject: PolicySubject; name: string; version: number; enabled: boolean }[] = editing
            ? [{ subject: { kind: editing.subject_type, id: editing.subject_id }, name: editing.name ?? "", version: editing.version, enabled: editing.enabled }]
            : selection.map(item => ({ subject: toModelSubject(item), name: item.name, version: 0, enabled: true }));
        const failed: Failure[] = [];
        const remaining: SelectedSubject[] = [];
        // One request per object keeps each save's version check and audit row (design decision 7).
        for (const [index, item] of targets.entries()) {
            try {
                await saveCreditRule(item.subject, { version: item.version, enabled: item.enabled, monthly_credits: credits });
            } catch (reason) {
                failed.push({ name: item.name, message: errorText(reason, item.subject.kind) });
                if (!editing) remaining.push(selection[index]);
            }
        }
        setPending(false);
        if (failed.length < targets.length) onSaved();
        if (!failed.length) {
            toast.show({ type: "success", message: t("dsh.creditsPage.saved") });
            onClose();
            return;
        }
        setFailures(failed);
        setSelection(remaining);
    };
    const close = () => {
        if (!dirty || pending) return onClose();
        bsConfirm({
            variant: "default",
            title: t("dsh.creditsPage.discardTitle"),
            desc: t("dsh.creditsPage.discardDesc"),
            canelTxt: t("dsh.creditsPage.keepEditing"),
            okTxt: t("dsh.creditsPage.discard"),
            onOk: next => { next(); onClose(); },
        });
    };

    const creditField = <div className="space-y-1.5">
        <label htmlFor={`${hintId}-credits`} className="text-sm">{t("dsh.unified.monthlyCredits")}</label>
        <Input id={`${hintId}-credits`} className="w-48" inputMode="decimal" value={credits} disabled={pending}
            status={validCredits ? undefined : "error"} aria-describedby={hintId}
            suffix={<span className="text-xs text-muted-foreground">{t("dsh.creditsPage.creditUnit")}</span>}
            onChange={event => setCredits(event.target.value.trim())} />
        <p id={hintId} role={validCredits ? undefined : "alert"} className={`text-xs ${validCredits ? "text-muted-foreground" : "text-destructive"}`}>
            {t("dsh.unified.creditRangeHint", { max: MAX_MONTHLY_CREDITS })}
        </p>
        {previewUser !== null && <CreditRulePreview userId={previewUser} credits={credits} enabled={editing?.enabled ?? true} />}
    </div>;
    const failureList = failures.length > 0 && <div role="alert" className="rounded-md bg-destructive/10 p-3 text-sm text-destructive">
        <p>{t("dsh.creditsPage.partialFailure")}</p>
        <ul className="mt-1 list-disc pl-5">{failures.map(item => <li key={item.name}><span className="font-medium">{item.name}</span><span className="ml-2">{item.message}</span></li>)}</ul>
    </div>;

    return <Modal open onOpenChange={open => { if (!open) onClose(); }} beforeClose={() => { close(); return false; }}
        size={editing ? "medium" : "large"} submitting={pending} closeLabel={t("dsh.unified.cancel")}
        title={t(editing ? "dsh.creditsPage.editTitle" : "dsh.unified.addCredits")}
        footer={<>
            <Button variant="outlined" color="default" disabled={pending} onClick={close}>{t("dsh.unified.cancel")}</Button>
            <Button loading={pending} disabled={!validCredits || (!editing && !selection.length)} onClick={() => void save()}>
                {t(pending ? "dsh.unified.saving" : "dsh.unified.save")}
            </Button>
        </>}>
        {editing ? <div className="space-y-4 py-1">
            <p className="flex gap-3 text-sm"><span className="text-muted-foreground">{t("dsh.creditsPage.subject")}</span><span>{editing.name}</span></p>
            {creditField}
            {failureList}
        </div> : <div className="flex h-[60vh] max-h-[640px] min-h-0 flex-col gap-4 py-1">
            <PermissionSubjectTabs value={tab} onChange={setTab} tabs={[
                { value: "user", label: permission("subject.user") },
                { value: "department", label: permission("subject.department") },
                { value: "user_group", label: permission("subject.userGroup") },
            ]} />
            <div className="min-h-0 flex-1 overflow-hidden">
                {tab === "user" && <SubjectSearchUser value={selection} onChange={setSelection} scopeKey="credit-users"
                    searchPlaceholder={searchLabel("user")} disabledIds={allocated("user")} fetchPage={async (keyword, page, signal) => {
                        const result = await getUsersApi({ name: keyword, page, pageSize: 50, withDepartmentPath: true }, { signal });
                        return { total: result.total, data: result.data.map(user => ({ ...user, user_id: Number(user.user_id) })) };
                    }} />}
                {tab === "department" && <SubjectSearchDepartment value={selection} onChange={setSelection} dataSource={source}
                    searchPlaceholder={searchLabel("department")} includeChildren showIncludeChildrenToggle={false} disabledIds={allocated("department")} />}
                {tab === "user_group" && <SubjectSearchUserGroup value={selection} onChange={setSelection} showBusinessId={false}
                    scopeKey="credit-groups" searchPlaceholder={searchLabel("user_group")} disabledIds={allocated("user_group")}
                    fetchPage={async (keyword, page) => {
                        const matches = options.filter(option => option.kind === "GROUP" && option.name.toLocaleLowerCase().includes(keyword.toLocaleLowerCase()));
                        return { data: matches.slice((page - 1) * 50, page * 50), total: matches.length };
                    }} />}
            </div>
            <p className="shrink-0 text-sm text-muted-foreground" aria-live="polite">{t("dsh.unified.selectedSubjects", { count: selection.length })}</p>
            <div className="shrink-0">{creditField}</div>
            {failureList}
        </div>}
    </Modal>;
}
