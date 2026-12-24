// @ts-strict-ignore
import { TableSkeletonRows } from "@/components/bs-ui/table/TableSkeletonRows";
import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import { Pagination, Button, SearchInput, toast } from '@bisheng/ui';
import { Tag } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";
import { useTranslation } from "react-i18next";




import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";
import { usePaginationLocale } from "@/hooks/usePaginationLocale";

import { userContext } from "@/contexts/userContext";
import { deleteUserGroupV2,listUserGroupsV2,UserGroupV2 } from "@/controllers/API/userGroups";
import { useContext,useEffect,useRef,useState } from "react";
import {
Table,
TableBody,
TableCell,
TableFooter,
TableHead,
TableHeader,
TableRow
} from "../../../components/bs-ui/table";
import EditUserGroup from "./EditUserGroup";

const COLUMN_WIDTHS = [200, 220, 160, 120, 150]
const TABLE_MIN_WIDTH = COLUMN_WIDTHS.reduce((total, width) => total + width, 0)

const isGroupCreator = (user: any, ug: UserGroupV2) => {
    const creatorId = Number(ug.create_user)
    const currentUserId = Number(user?.user_id)
    return Number.isFinite(creatorId)
        && Number.isFinite(currentUserId)
        && creatorId === currentUserId
}

export const canDeleteUserGroup = (user: any, ug: UserGroupV2) => {
    if (user?.role === "admin") return true
    const isUserGroupManager =
        user?.can_manage_user_groups
        || user?.is_department_admin
        || user?.is_child_admin
    if (isUserGroupManager && isGroupCreator(user, ug)) return true
    return false
}

/** Mirrors the backend guard on PUT /user-groups/{id}: super admin or creator only. */
export const canEditUserGroup = (user: any, ug: UserGroupV2) => {
    if (user?.role === "admin") return true
    return isGroupCreator(user, ug)
}

export default function UserGroups() {
    const { t } = useTranslation()
    const paginationLocale = usePaginationLocale();
    const { user } = useContext(userContext)
    const [userGroups, setUserGroups] = useState<UserGroupV2[]>([])
    const [total, setTotal] = useState(0)
    const [page, setPage] = useState(1)
    const [keyword, setKeyword] = useState("")
    const [loading, setLoading] = useState(true)
    const [userGroup, setUserGroup] = useState<UserGroupV2 | Record<string, never> | null>(null)
    const tempRef = useRef<UserGroupV2[]>([])

    const PAGE_SIZE = 20

    const loadData = async (nextPage = page, nextKeyword = keyword) => {
        setLoading(true)
        try {
            const res = await listUserGroupsV2({
                page: nextPage,
                limit: PAGE_SIZE,
                keyword: nextKeyword || undefined,
            })
            const records = res?.data ?? []
            setUserGroups(records)
            tempRef.current = records
            setTotal(res?.total ?? records.length)
            setPage(nextPage)
        } finally {
            setLoading(false)
        }
    }

    const handleSearch = (e) => {
        const word = e.target.value
        setKeyword(word)
        loadData(1, word).catch(() => {
            setUserGroups([])
            tempRef.current = []
            setTotal(0)
        })
    }
    const handleDelete = (ug: UserGroupV2) => {
        bsConfirm({
            title: t("prompt"),
            desc: t('system.deleteGroup', { name: ug.group_name }),
            okTxt: t('delete'),
            onOk: async (next) => {
                    await deleteUserGroupV2(ug.id).then(() => loadData())
                    toast.show({ type: "success", message: String(t("deleteSuccess") ?? '') })
                    next()
            },
        })
    }

    const checkSameName = (name: string) => {
        return (userGroups.find(ug =>
            ug.group_name === name && ug.id !== (userGroup as UserGroupV2)?.id))
    }
    const handleChange = async (flag: boolean) => {
        if (flag) {
            try {
                await loadData()
            } catch {
                setUserGroups([])
                tempRef.current = []
                setTotal(0)
            }
        }
        setUserGroup(null)
    }

    useEffect(() => {
        loadData().catch(() => {
            setUserGroups([])
            tempRef.current = []
            setTotal(0)
        })
    }, [])

    if (userGroup !== null) return <EditUserGroup
        key={(userGroup as UserGroupV2).id ?? 'new'}
        data={userGroup}
        onBeforeChange={checkSameName}
        onChange={handleChange}
    />

    const displayCreator = (ug: UserGroupV2) => {
        const name = ug.create_user_name?.trim()
        if (name) return name
        const fromList = ug.group_admins?.map((a) => a.user_name).filter(Boolean).join(", ")
        if (fromList) return fromList
        return ug.create_user != null ? String(ug.create_user) : "—"
    }

    return <div className="relative">
        <div className="h-[calc(100vh-128px-var(--license-banner-h,0px))] overflow-y-auto pb-10">
            <div className="flex gap-6 items-center justify-end">
                <div className="w-[180px] relative">
                    <SearchInput placeholder={t('system.groupName')} onChange={handleSearch}></SearchInput>
                </div>
                <Button className="flex justify-around" disabled={loading} onClick={() => setUserGroup({})}>
                    <Outlined.Plus className="size-4 shrink-0" />
                    <span className="text-[#fff] mx-4">{t('create')}</span>
                </Button>
            </div>
            <div className="relative min-h-[240px]">
                <Table
                    noScroll
                    className="mb-10 table-fixed"
                    style={{ minWidth: TABLE_MIN_WIDTH }}
                >
                    <colgroup>
                        {COLUMN_WIDTHS.map((width, index) => <col key={index} style={{ width }} />)}
                    </colgroup>
                    <TableHeader>
                        <TableRow>
                            <TableHead>
                                {t('system.groupName')}
                            </TableHead>
                            <TableHead>
                                {t('system.groupCreator')}
                            </TableHead>
                            <TableHead>
                                {t('system.changeTime')}
                            </TableHead>
                            <TableHead>
                                {t('system.groupVisibility')}
                            </TableHead>
                            <TableHead className="text-right">
                                {t('operations')}
                            </TableHead>
                        </TableRow>
                    </TableHeader>
                    <TableBody aria-busy={loading}>
                        {loading && !userGroups.length && <TableSkeletonRows widths={["64%", "52%", "72%", "42%", null]} />}
                        {userGroups.map((ug) => (
                            <TableRow key={ug.id}>
                                <TableCell className="font-medium">{ug.group_name}</TableCell>
                                <TableCell className="break-all">{displayCreator(ug)}</TableCell>
                                <TableCell>
                                    {(ug.update_time || "").replace("T", " ")}
                                </TableCell>
                                <TableCell>
                                    <Tag size="small" color="default">
                                        {ug.visibility === 'private' ? t('system.visibilityPrivate') : t('system.visibilityPublic')}
                                    </Tag>
                                </TableCell>
                                <TableCell
                                    className="whitespace-nowrap text-right"
                                >
                                    <div className="flex justify-end gap-2">
                                        <Button size="small" variant="link" disabled={loading || !canEditUserGroup(user, ug)} onClick={() => setUserGroup({ ...ug })}>{t('edit')}</Button>
                                        <Button size="small" variant="link" color="danger" disabled={loading || !canDeleteUserGroup(user, ug)} onClick={() => handleDelete(ug)}>{t('delete')}</Button>
                                    </div>
                                </TableCell>
                            </TableRow>
                        ))}
                    </TableBody>
                    <TableFooter>
                        {!loading && !userGroups.length && <TableRow>
                            <TableCell colSpan={5} className="text-center text-gray-400">{t('build.empty')}</TableCell>
                        </TableRow>}
                    </TableFooter>
                </Table>
                {loading && !!userGroups.length && (
                    <div className="absolute inset-0 z-10 flex items-center justify-center bs-loading-delay">
                        <LoadingState size="inline" label={t('bench.loading')} />
                    </div>
                )}
            </div>
        </div>
        <div className="bisheng-table-footer px-6 bg-background-login">
            <div className="flex items-center gap-2">
                <p className="desc">{t('system.userGroupList')}.</p>
            </div>
            <Pagination locale={paginationLocale}
                className="m-0 w-auto justify-end"
                disabled={loading}
                showTotal
                current={page}
                pageSize={PAGE_SIZE}
                total={total}
                onChange={(nextPage) => {
                    if (loading) return
                    loadData(nextPage).catch(() => {
                        setUserGroups([])
                        tempRef.current = []
                        setTotal(0)
                    })
                }}
            />
        </div>
    </div>
}
