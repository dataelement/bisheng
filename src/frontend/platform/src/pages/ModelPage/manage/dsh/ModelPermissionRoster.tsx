import { permissionDialogClassName, PermissionSubjectIdentity, PermissionSubjectTabs } from '@/components/bs-comp/permission/PermissionSubjectLayout'
import { SubjectSearchDepartment } from '@/components/bs-comp/permission/SubjectSearchDepartment'
import { SubjectSearchUser } from '@/components/bs-comp/permission/SubjectSearchUser'
import { SubjectSearchUserGroup } from '@/components/bs-comp/permission/SubjectSearchUserGroup'
import type { SelectedSubject, SubjectType } from '@/components/bs-comp/permission/types'
import { Button } from "@bisheng/ui";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/bs-ui/dialog'

import type { ModelVisibility, PolicySubjectOption } from '@/controllers/API/dshUnified'
import { getUsersApi } from '@/controllers/API/user'
import { Search, Trash2 } from 'lucide-react'
import { useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { modelDepartmentSource, modelSubjectKinds, toModelSubject } from './modelPermissionSubjects'

interface ModelPermissionRosterProps {
    model: { id: number; name: string }
    value: ModelVisibility
    options: PolicySubjectOption[]
    disabled: boolean
    onChange: (value: ModelVisibility) => void
}

export function ModelPermissionRoster({ model, value, options, disabled, onChange }: ModelPermissionRosterProps) {
    const { t } = useTranslation()
    const permission = (key: string) => t(key, { ns: 'permission' })
    const grantContentRef = useRef<HTMLDivElement>(null)
    const [tab, setTab] = useState<SubjectType>('user')
    const [grantTab, setGrantTab] = useState<SubjectType>('user')
    const [search, setSearch] = useState('')
    const [adding, setAdding] = useState(false)
    const [selection, setSelection] = useState<SelectedSubject[]>([])
    const source = useMemo(() => modelDepartmentSource(options, String(model.id)), [options, model.id])
    const usersById = new Map(value.users?.map(user => [user.value, user]))
    const tabs = [
        { value: 'user' as const, label: permission('subject.user') },
        { value: 'department' as const, label: permission('subject.department') },
        { value: 'user_group' as const, label: permission('subject.userGroup') },
    ]
    const searchLabel = (type: SubjectType) => t({ user: 'dsh.unified.searchUser', department: 'dsh.unified.searchDepartment', user_group: 'dsh.unified.searchGroup' }[type])
    const subjectName = (kind: string, id: number) => kind === 'USER'
        ? usersById.get(id)?.label ?? `#${id}`
        : options.find(option => option.kind === kind && option.id === id)?.name ?? `#${id}`
    const rows = value.subjects.filter(subject => subject.kind === modelSubjectKinds[tab]
        && subjectName(subject.kind, subject.id).toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()))
    const alreadySelected = (type: SubjectType) => value.subjects.filter(subject => subject.kind === modelSubjectKinds[type]).map(subject => subject.id)
    const add = () => {
        const subjects = [...value.subjects]
        for (const selected of selection.map(toModelSubject)) {
            if (!subjects.some(subject => subject.kind === selected.kind && subject.id === selected.id)) subjects.push(selected)
        }
        const users = new Map(usersById)
        for (const selected of selection.filter(subject => subject.type === 'user')) {
            users.set(selected.id, { value: selected.id, label: selected.name, avatar: selected.avatar })
        }
        onChange({ ...value, subjects, users: [...users.values()] })
        setAdding(false)
        setSelection([])
    }
    return <>
        <div className="flex min-h-0 flex-1 flex-col">
            <div className="flex items-center justify-between gap-3">
                <PermissionSubjectTabs tabs={tabs} value={tab} onChange={next => { setTab(next); setSearch(''); }} />
                <Button type="button" disabled={disabled} className="h-8 shrink-0 rounded-[6px] px-3 text-[14px] leading-[22px]"
                    onClick={() => { setGrantTab(tab); setSelection([]); setAdding(true) }}>{permission('dialog.tabGrant')}</Button>
            </div>
            <div className="mt-3 flex min-h-0 flex-1 flex-col gap-3 overflow-hidden p-0">
                <div className="relative shrink-0">
                    <Search aria-hidden="true" className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-[#999999]" />
                    <input type="search" aria-label={searchLabel(tab)} placeholder={searchLabel(tab)} value={search} onChange={event => setSearch(event.target.value)}
                        className="h-9 w-full rounded-[6px] border border-[#EBECF0] bg-white pl-9 pr-3 text-sm outline-none focus:border-[#C9CDD4]" />
                </div>
                <div className="min-h-0 flex-1 overflow-y-auto">
                    {rows.map(subject => <article key={subject.id} className="flex min-h-[58px] items-center gap-4 border-b border-[#F2F3F5] py-3 last:border-b-0">
                        <PermissionSubjectIdentity type={tab} name={subjectName(subject.kind, subject.id)}
                            avatarName={usersById.get(subject.id)?.label ?? null} avatar={usersById.get(subject.id)?.avatar}
                            metadata={subject.kind === 'DEPARTMENT' ? permission('source.includeChildren') : undefined} />
                        <span className="text-sm text-muted-foreground">{t('dsh.unified.canUse')}</span>
                        <Button type="button" variant="text" iconOnly disabled={disabled}
                            aria-label={`${permission('grant.remove')} ${subjectName(subject.kind, subject.id)}`}
                            onClick={() => onChange({ ...value, subjects: value.subjects.filter(item => item.kind !== subject.kind || item.id !== subject.id) })}>
                            <Trash2 aria-hidden="true" className="size-4 text-muted-foreground" />
                        </Button>
                    </article>)}
                    {!rows.length && <p className="py-10 text-center text-sm text-muted-foreground">{permission(search ? 'empty.searchResults' : 'list.emptyForSubject')}</p>}
                </div>
            </div>
        </div>
        <Dialog open={adding} onOpenChange={setAdding}>
            <DialogContent ref={grantContentRef} className={`${permissionDialogClassName} p-5`} onOpenAutoFocus={event => {
                event.preventDefault()
                requestAnimationFrame(() => grantContentRef.current?.focus({ preventScroll: true }))
            }}>
                <DialogHeader className="shrink-0"><DialogTitle>{permission('dialog.tabGrant')} - {model.name}</DialogTitle>
                    <DialogDescription className="sr-only">{t('dsh.unified.visibilityHelp')}</DialogDescription></DialogHeader>
                <div className="mt-4 flex items-center gap-3">
                    <PermissionSubjectTabs tabs={tabs} value={grantTab} onChange={setGrantTab} />
                    {grantTab === 'department' && <span className="text-sm text-muted-foreground">{permission('source.includeChildren')}</span>}
                </div>
                <div className="mt-4 min-h-0 flex-1 overflow-hidden">
                    {grantTab === 'user' && <SubjectSearchUser value={selection} onChange={setSelection} scopeKey={`model-users:${model.id}`}
                        searchPlaceholder={searchLabel('user')} disabledIds={alreadySelected('user')} fetchPage={async (keyword, page, signal) => {
                            const result = await getUsersApi({ name: keyword, page, pageSize: 50, withDepartmentPath: true }, { signal })
                            return { total: result.total, data: result.data.map(user => ({ ...user, user_id: Number(user.user_id) })) }
                        }} />}
                    {grantTab === 'department' && <SubjectSearchDepartment value={selection} onChange={setSelection}
                        searchPlaceholder={searchLabel('department')} dataSource={source} includeChildren showIncludeChildrenToggle={false} disabledIds={alreadySelected('department')} />}
                    {grantTab === 'user_group' && <SubjectSearchUserGroup value={selection} onChange={setSelection}
                        showBusinessId={false} scopeKey={`model-groups:${model.id}`} searchPlaceholder={searchLabel('user_group')} disabledIds={alreadySelected('user_group')}
                        fetchPage={async (keyword, page) => {
                            const matches = options.filter(option => option.kind === 'GROUP' && option.name.toLocaleLowerCase().includes(keyword.toLocaleLowerCase()))
                            return { data: matches.slice((page - 1) * 50, page * 50), total: matches.length }
                        }} />}
                </div>
                <div className="mt-4 flex shrink-0 items-center justify-between border-t pt-4">
                    <p className="text-sm text-muted-foreground" aria-live="polite">{t('dsh.unified.selectedSubjects', { count: selection.length })}</p>
                    <div className="flex gap-2"><Button variant="outlined" onClick={() => setAdding(false)}>{t('dsh.unified.cancel')}</Button>
                        <Button disabled={!selection.length} onClick={add}>{t('dsh.unified.addToDraft')}</Button></div>
                </div>
            </DialogContent>
        </Dialog>
    </>
}
