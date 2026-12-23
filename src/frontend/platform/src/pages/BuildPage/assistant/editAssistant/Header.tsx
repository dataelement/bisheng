// @ts-strict-ignore
import AppAvator from "@/components/bs-comp/cardComponent/avatar";
import { PermissionDialog } from "@/components/bs-comp/permission/PermissionDialog";
import { hasResourceAction,useResourceActions } from "@/components/bs-comp/permission/useResourceActions";

import { Dialog,DialogTrigger } from "@/components/bs-ui/dialog";
import { useAssistantStore } from "@/store/assistantStore";
import { OnlineState } from "@/types/flow";
import { Button, Tabs, Tag } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
import { useEffect,useRef,useState } from "react";
import { useTranslation } from "react-i18next";
import { useNavigate } from "react-router-dom";
import EditAssistantDialog from "./EditAssistantDialog";

const APP_HEADER_ACTIONS = [
    'edit',
    'publish',
    'unpublish',
    'manage_permission',
]

export default function Header({ loca, onSave, onLine, onTabChange, canEdit: canEditProp, changed = false }) {
    const { t } = useTranslation()
    const navigate = useNavigate()

    const { assistantState, dispatchAssistant } = useAssistantStore()
    const assistantId = assistantState?.id ? String(assistantState.id) : ''
    const { actions } = useResourceActions('assistant', assistantId ? [assistantId] : [], APP_HEADER_ACTIONS)
    const canManage = assistantId ? hasResourceAction(actions, assistantId, 'manage_permission') : false
    const canEdit = canEditProp ?? (assistantId ? hasResourceAction(actions, assistantId, 'edit') : false)
    const canPublish = assistantId ? hasResourceAction(actions, assistantId, 'publish') : false
    const canUnpublish = assistantId ? hasResourceAction(actions, assistantId, 'unpublish') : false
    const [editShow, setEditShow] = useState(false);
    const [permDialogOpen, setPermDialogOpen] = useState(false);

    const needSaveRef = useRef(false)
    useEffect(() => {
        if (needSaveRef.current) {
            needSaveRef.current = false
            onSave()
        }
    }, [assistantState])
    const handleEditSave = (form) => {
        dispatchAssistant('setBaseInfo', form)
        setEditShow(false)
        needSaveRef.current = true
    }

    const [tabType, setTabType] = useState('edit')
    const isOnline = assistantState.status === OnlineState.OnLine
    return <div className="grid h-14 shrink-0 grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-4 border-b border-border-base bg-bg-page px-4">
        <div className="flex min-w-0 items-center gap-2">
            <Button variant="text" size="medium" aria-label={t('back')} title={t('back')} onClick={() => window.history.length > 1 ? navigate(-1) : navigate('/build/apps')} color="default" iconOnly><Outlined.Left className="h-4 w-4" /></Button>
            <AppAvator id={assistantState.name} url={assistantState.viewLogo || assistantState.logo} flowType={5} className="size-7 shrink-0"></AppAvator>
            <span id="app-title" title={assistantState.name} className="truncate text-h4 font-medium text-text-1">{assistantState.name}</span>
            {/* edit dialog */}
            <Dialog open={editShow} onOpenChange={setEditShow}>
                <DialogTrigger asChild>
                    <Button variant="text" size="small" disabled={!canEdit} color="default" iconOnly aria-label={t('build.editAssistant')} title={t('build.editAssistant')}><Outlined.Edit className="w-4 h-4" /></Button>
                </DialogTrigger>
                {
                    editShow && <EditAssistantDialog
                        logo={assistantState.logo || ''}
                        viewLogo={assistantState.viewLogo || ''}
                        name={assistantState.name}
                        desc={assistantState.desc}
                        onSave={handleEditSave}
                        loca={loca}
                    ></EditAssistantDialog>
                }
            </Dialog>
            <Tag size="small" className="shrink-0" color={isOnline ? 'success' : 'default'}>{t(isOnline ? 'build.statusOnline' : 'build.statusOffline')}</Tag>
            {changed && canEdit && <span role="status" className="shrink-0 whitespace-nowrap text-caption text-text-2">{t('build.unsavedChanges')}</span>}
        </div>
        {canEdit ? <Tabs activeKey={tabType} onChange={value => { setTabType(value); onTabChange(value) }}
            items={[
                { key: 'edit', label: t('api.assistantOrchestration') },
                ...(canEdit ? [{ key: 'api', label: t('api.externalPublishing') }] : []),
            ]} /> : <span>{t('api.assistantOrchestration')}</span>}
        <div className="flex min-w-0 items-center justify-end gap-2">
            {canManage && assistantState?.id && (
                <Button type="button" variant="text" onClick={() => setPermDialogOpen(true)} color="default" aria-label={t('build.authorizationManagement')} title={t('build.authorizationManagement')}>
                    <Outlined.PeopleSafe />
                    <span className="max-[1199px]:hidden">{t('build.authorizationManagement')}</span>
                </Button>
            )}
            <Button variant="outlined" type="button" disabled={!canEdit} onClick={onSave} color="default" data-testid="assistant-save">{t('build.save')}</Button>
            {(isOnline ? canUnpublish : canPublish) ? (
                <Button type="submit" variant={isOnline ? 'outlined' : 'solid'} color={isOnline ? 'default' : 'primary'} onClick={() => onLine(assistantState.status === OnlineState.OffLine)} data-testid="assistant-online-toggle" data-online={isOnline}>
                    {isOnline ? t('build.takeOffline') : t('build.goOnline')}
                </Button>
            ) : null}
            {canManage && assistantState?.id ? (
                <PermissionDialog
                    open={permDialogOpen}
                    onOpenChange={setPermDialogOpen}
                    resourceType="assistant"
                    resourceId={String(assistantState.id)}
                    resourceName={assistantState.name || ""}
                />
            ) : null}
        </div>
    </div>
};
