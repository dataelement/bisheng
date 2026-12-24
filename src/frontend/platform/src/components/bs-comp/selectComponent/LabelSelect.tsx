// @ts-strict-ignore
import { Input, SearchInput, toast } from '@bisheng/ui';
import { TrashIcon } from "@/components/bs-icons";
import { bsConfirm } from "@/components/bs-ui/alertDialog/useConfirm";
import { Checkbox } from '@bisheng/ui';

import { Label } from "@/components/bs-ui/label";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/bs-ui/popover";

import { userContext } from "@/contexts/userContext";
import {
    createLabelApi,
    createLinkApi,
    deleteLabelApi,
    deleteLinkApi,
    updateLabelApi
} from "@/controllers/API/label";
import { showApiError } from "@/controllers/request";
import { Plus, SquarePen } from "lucide-react";
import { useContext, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

export enum UPDATETYPE {
    DELETELINK = 'deleteLink',
    CREATELINK = 'createLink',
    UPDATENAME = 'updateName',
    CREATELABEL = 'createLabel',
    DELETELABEL = 'deleteLabel'
}

export default function LabelSelect({ labels, all, children, resource, onUpdate }) {
    const [open, setOpen] = useState(false)
    const [data, setData] = useState([])
    const { user } = useContext(userContext)
    const canManageLabels = user.role === 'admin' || user.is_global_super || user.is_child_admin
    const dataRef = useRef([])

    const { t } = useTranslation()

    useEffect(() => {
        const newData = all.map(d => {
            if (dataRef.current.length) {
                // change name
                const oldItem = dataRef.current.find(l => l.value === d.value)
                return d ? { ...oldItem, label: d.label, value: d.value } : oldItem
            }
            const res = labels.find(l => l.value === d.value)
            return res ? { ...d, selected: true } : d
        })
        dataRef.current = newData
        setData(newData)
    }, [all])

    const handleEdit = (id) => {
        setData(pre => pre.map(d => ({ ...d, edit: d.value === id })))
    }

    // flow_type -> ResourceTypeEnum. 5 (assistant) -> 3, 1 (legacy skill) -> 2,
    // 35 (F054 hosted application) -> 10, everything else (10 = workflow) -> 5.
    const resourceTypeOf = (flowType) =>
        flowType === 5 ? 3 : flowType === 1 ? 2 : flowType === 35 ? 10 : 5

    const handleChecked = (id) => {
        const type = resourceTypeOf(resource.type)
        setData(pre => {
            const newData = pre.map(d => d.value === id ? { ...d, selected: !d.selected } : d)
            const cur = newData.find(d => d.value === id)
            ;(cur.selected ? createLinkApi(id, resource.id, type) : deleteLinkApi(id, resource.id, type)).then(() => {
                    onUpdate({
                        type: cur.selected ? UPDATETYPE.CREATELINK : UPDATETYPE.DELETELINK,
                        data: cur
                    })
                }).catch(error => {
                    setData(previous => previous.map(d => d.value === id ? { ...d, selected: !cur.selected } : d))
                    showApiError(error)
                })
            return newData
        })
    }

    const nameRef = useRef('')
    const handleChange = (e, id) => {
        nameRef.current = id ? dataRef.current.find(d => d.value === id).label : ''
        setData(pre => pre.map(d => d.value === id ? { ...d, label: e.target.value } : d))
    }

    const errorRestName = (preName, id) => { //错误发生回退初值
        preName
            ? setData(pre => pre.map(d => d.value === id ? { ...d, label: nameRef.current } : d))
            : setData(pre => pre.filter(d => d.value))
    }

    const handleSave = async (e, id) => {
        if (e.key === 'Enter') {
            setData(pre => pre.map(d => d.value === id ? { ...d, edit: false } : d))
            const label = data.find(d => d.value === id)
            if (label.label.length > 10) {
                errorRestName(nameRef.current, id)
                return toast.show({ type: 'warning', message: [String(t('prompt') ?? ''), String(t('tag.labelMaxLength') ?? '')].filter(Boolean).join('\n') })
            }
            await updateLabelApi(id, label.label).then((res: any) => {
                setData(pre => {
                    const newData = pre.map(d => d.value ? d : { ...d, label: res.name, value: res.id })
                    dataRef.current = newData
                    return newData
                })
                onUpdate({
                    type: UPDATETYPE.UPDATENAME,
                    data: label
                })
                return toast.show({ type: 'success', message: [String(t('prompt') ?? ''), String(id ? t('updateSuccess') : t('createSuccess') ?? '')].filter(Boolean).join('\n') })
            }).catch(error => {
                errorRestName(nameRef.current, id)
                showApiError(error)
            })
        }
    }

    const handleDelete = (label) => {
        bsConfirm({
            title: t('prompt'),
            desc: t('tag.confirmDeleteLabel', { label: label.label }),
            okTxt: t('confirm'),
            onOk(next) {
                return deleteLabelApi(label.value).then(() => {
                    onUpdate({
                        type: UPDATETYPE.DELETELABEL,
                        data: label
                    })
                    toast.show({ type: 'success', message: [String(t('prompt') ?? ''), String(t('deleteSuccess') ?? '')].filter(Boolean).join('\n') })
                    next()
                })
            }
        })
    }

    const handleOpenChange = (b) => { // 可用于整体保存
        setOpen(b)
        setData(pre => pre.map(d => ({ ...d, edit: false })))
    }

    const [keyword, setKeyword] = useState('')
    const handleSearch = (e) => {
        const key = e.target.value
        setKeyword(key)
        const newData = dataRef.current.filter(d => d.label.toUpperCase().includes(key.toUpperCase()))
        setData(newData)
    }

    const handleAdd = () => {
        if (keyword.length > 10) {
            return toast.show({ type: 'warning', message: [String(t('prompt') ?? ''), String(t('tag.labelMaxLength') ?? '')].filter(Boolean).join('\n') })
        }
        createLabelApi(keyword).then((res: any) => {
            const addItem = { label: res.name, value: res.id, edit: false, selected: false }
            dataRef.current = [addItem, ...dataRef.current]
            setData([addItem])
            onUpdate({
                type: UPDATETYPE.CREATELABEL,
                data: addItem
            })
        })
    }

    const showAdd = useMemo(() => {
        if (data.length === 1 && data[0].label === keyword) {
            return false
        }
        return true
    }, [data])

    return <Popover open={open} onOpenChange={handleOpenChange}>
        <PopoverTrigger asChild>
            {children}
        </PopoverTrigger>
        <PopoverContent className="z-[20]" onClick={(e) => e.stopPropagation()}>
            <div>
                <SearchInput placeholder={t('chat.searchLabels')} value={keyword} onChange={handleSearch} onKeyDown={(e) => {
                        if (e.key === 'Enter') {
                            (!data.length && canManageLabels) ? handleAdd() : null
                        }
                    }} className={"w-[240px]"} />
            </div>
            <div className="mt-4 h-[200px] overflow-y-auto">
                {data.map(d => <div key={d.value} className="flex group justify-between h-8 rounded-sm px-2 hover:bg-[#EBF0FF] dark:hover:bg-gray-700">
                    <div className="flex place-items-center space-x-2">
                        <Checkbox className="peer" id={d.value} checked={d.selected} onCheckedChange={() => handleChecked(d.value)} />
                        {
                            d.edit
                                ? <Input autoFocus type="text" value={d.label || ''} onChange={(e) => handleChange(e, d.value)} onKeyDown={(e) => handleSave(e, d.value)} className={"h-6"} />
                                : <Label htmlFor={d.value} className="cursor-pointer">{d.label}</Label>
                        }
                    </div>
                    {canManageLabels && <div className="flex place-items-center gap-2 opacity-0 group-hover:opacity-100">
                        <SquarePen className="size-4 cursor-pointer text-muted-foreground" onClick={() => handleEdit(d.value)} />
                        <TrashIcon className="cursor-pointer text-muted-foreground" onClick={() => handleDelete(d)} />
                    </div>}
                </div>)}
                {(keyword && showAdd && canManageLabels) && <div onClick={handleAdd}
                    className="flex group items-center h-8 rounded-sm bg-[#EBF0FF] dark:bg-gray-700 cursor-pointer">
                    <Plus className="mx-2 text-[#727C8F]" />
                    <span>{t('create')}”{keyword}”</span>
                </div>}
            </div>
        </PopoverContent>
    </Popover>
}
