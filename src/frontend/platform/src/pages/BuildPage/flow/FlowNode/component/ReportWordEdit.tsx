// @ts-strict-ignore
import { Button, toast } from '@bisheng/ui';
import { Loader2 } from "lucide-react";
import { LoadingIcon } from "@/components/bs-icons/loading";

import { DialogClose } from "@/components/bs-ui/dialog";

import { getWorkflowReportTemplate,saveWorkflowReportTemplate } from "@/controllers/API/workflow";
import { showApiError } from "@/controllers/request";
import { uploadFileWithProgress } from "@/modals/UploadModal/upload";
import Word from "@/pages/Report/components/Word";
import { Outlined } from "bisheng-icons";

import { useCallback,useEffect,useRef,useState } from "react";
import { useTranslation } from "react-i18next";
import { useParams } from "react-router-dom";
import SelectVar from "./SelectVar";
interface ReportWordEditProps {
    versionKey: string
    nodeId: string
    onChange: (key: string) => void
    onSavingChange?: (saving: boolean) => void
}

export default function ReportWordEdit({ versionKey, nodeId, onChange, onSavingChange }: ReportWordEditProps) {
    const { t } = useTranslation()

    const { id: flowId } = useParams();
    const [saving, setSaving] = useState(false)

    const { docx, loading, pageLoading, createDocx, importDocx } = useReport(versionKey, flowId, onChange)

    // inset var
    const iframeRef = useRef(null)
    const handleInset = (value) => {
        if (!iframeRef.current) return
        const iframeDom = iframeRef.current.querySelector('iframe')
        if (!iframeDom) return
        // console.log('value :>> ', value);
        iframeDom.contentWindow.postMessage(JSON.stringify({
            type: "onExternalPluginMessage",
            action: 'insetMarker',
            data: value
        }), '*');
    }
    const [show, setShow] = useState(true) // 处理var select聚焦问题

    // Placeholders carry the node name so a template with several variables is
    // readable, but the backend still resolves values by node id — renaming a
    // node must not break an existing template. Strip the characters that would
    // break the `{{name|nodeId.field}}` shape out of the name.
    const buildMarker = (node, varValue: string) => {
        const key = `${node.id}.${varValue}`
        const displayName = (node.name || '').replace(/[{}|]/g, '').trim()
        return displayName ? `${displayName}|${key}` : key
    }

    const syncing = useRef(false)
    const revision = useRef(0)
    const handleDocumentStateChange = useCallback((event: { data: boolean }) => {
        syncing.current = event.data
        if (event.data) revision.current++
    }, [])

    const handleSave = async () => {
        if (saving) return
        setSaving(true)
        onSavingChange?.(true)
        try {
            // The command service only sees edits already synced by the iframe.
            const deadline = Date.now() + 10000
            while (syncing.current && iframeRef.current && Date.now() < deadline) {
                await new Promise(resolve => setTimeout(resolve, 100))
            }
            if (!iframeRef.current) return
            const requestedRevision = revision.current
            const result = syncing.current ? null : await saveWorkflowReportTemplate(docx.key, flowId)
            if (result?.saved && requestedRevision === revision.current) {
                toast.show({ type: 'success', message: String(t('report.saveSuccess')) })
            } else {
                toast.show({ type: 'error', message: String(t('report.saveUnconfirmed')) })
            }
        } catch (error) {
            showApiError(error)
        } finally {
            setSaving(false)
            onSavingChange?.(false)
        }
    }

    if (pageLoading) return <div className="bs-loading-delay absolute w-full h-full top-0 left-0 flex justify-center items-center z-10 bg-primary/20">
        <LoadingIcon className="size-10" />
    </div>

    // new
    if (!docx.path && docx.source_kind !== 'empty') return <div className="relative size-full">
        <div className="absolute -top-10 z-10 flex gap-4">
            <DialogClose className="">
                <Button variant="outlined" size="medium" color="default" iconOnly><Outlined.Left size={16} /></Button>
            </DialogClose>
        </div>
        <div className="bg-accent size-full flex justify-center items-center">
            <div className="border rounded-md p-8 py-10 w-1/2 bg-card">
                <p className="text-xl">{t('report.reportTemplate')}</p>
                <p className="text-sm mt-2">{t('report.reportDescription')}</p>
                <div className="flex gap-2 mt-4">
                    <Button size="small" className="w-full" onClick={createDocx}>{t('report.newButton')}</Button>
                    <Button variant="filled" disabled={loading} size="small" className="w-full border-gray-200" onClick={importDocx} color="default" loading={loading}>

                        {t('report.importButton')}
                    </Button>
                </div>
            </div>
        </div>
    </div>

    return <div className="relative size-full">
        {loading && <div className="absolute w-full h-full top-0 left-0 flex justify-center items-center z-10 bg-primary/20">
            <Loader2 className="size-4 animate-spin text-primary" />
        </div>}
        <div className="flex h-full">
            <div ref={iframeRef} className="relative flex-1 border bg-accent">
                <div className="absolute -top-10 z-10 flex gap-4">
                    <DialogClose disabled={saving}>
                        <Button variant="outlined" size="medium" color="default" iconOnly><Outlined.Left size={16} /></Button>
                    </DialogClose>
                    {show && <SelectVar
                        nodeId={nodeId}
                        itemKey={''}
                        align="normal"
                        onSelect={(E, v) => {
                            handleInset(buildMarker(E, v.value))
                            setShow(false)
                            setTimeout(() => {
                                setShow(true)
                            }, 1);
                        }}>
                        <Button>{t('inserVar')}<Outlined.Down size={14} /></Button>
                    </SelectVar>}
                    <Button disabled={saving} onClick={handleSave} loading={saving}>

                        {t('report.saveTemplate')}
                    </Button>
                </div>
                <Word data={docx} workflow onDocumentStateChange={handleDocumentStateChange} />
                {/* <LabelPanne onInset={handleInset}></LabelPanne> */}
            </div>
        </div>
    </div >
};


const useReport = (versionKey, flowId, onchange) => {
    const { t } = useTranslation();
    const [loading, setLoading] = useState(false)
    const [pageLoading, setPageLoading] = useState(true)

    const [docx, setDocx] = useState({
        key: '',
        path: ''
    })

    useEffect(() => {
        getWorkflowReportTemplate(versionKey, flowId).then(res => {
            setPageLoading(false)
            setDocx({
                key: res.version_key,
                path: res.url
            })
            console.warn('REPORT:读取报告所用KEY是 :>> ', versionKey);
            console.warn('REPORT:读取报告所后变更KEY是 :>> ', res.version_key);
            onchange(res.version_key)
        }).catch(showApiError).finally(() => setPageLoading(false))
    }, [])


    const handleCreate = () => {
        setDocx(doc => ({ key: doc.key, path: '', source_kind: 'empty' }))
    }

    const handleImport = () => {
        // 上传
        // Create a file input element
        const input = document.createElement("input");
        input.type = "file";
        input.accept = ".doc, .docx";
        input.style.display = "none"; // Hidden from view
        input.multiple = false; // Allow only one file selection

        input.onchange = async (e: Event) => {
            const file = (e.target as HTMLInputElement).files?.[0];
            if (!file) return;
            setLoading(true);
            try {
                const res = await uploadFileWithProgress(file, () => {});
                if (!res?.file_path || !res?.preview_upload_ref) {
                    throw new Error(String(t('flow:wordEditorLoadFailed')));
                }
                setDocx(doc => ({ key: doc.key, path: res.file_path, preview_upload_ref: res.preview_upload_ref }));
            } catch (error) {
                showApiError(error);
            } finally {
                setLoading(false);
            }
        };

        input.click();
    }

    return {
        loading,
        pageLoading,
        docx,
        createDocx: handleCreate,
        importDocx: handleImport
    }
}
