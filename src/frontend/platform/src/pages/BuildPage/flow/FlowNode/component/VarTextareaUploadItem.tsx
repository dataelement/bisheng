// @ts-strict-ignore
import { isVarInFlow } from "@/util/flowUtils";
import useFlowStore from "../../flowStore";
import SelectVar from "./SelectVar";

import { Label } from "@/components/bs-ui/label";
import { uploadFileWithProgress } from "@/modals/UploadModal/upload";
import { Tag } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";

import { useEffect,useRef,useState } from "react";
import { useTranslation } from "react-i18next";
import { useParams } from "react-router-dom";
import VarInput from "./VarInput";

export default function VarTextareaUploadItem({ nodeId, data, onChange, onValidate, onVarEvent, i18nPrefix }) {
    const { flow } = useFlowStore();
    const handleInputChange = (msg) => {
        onChange({ msg, files })
    }
    // Handle file upload
    const handleFilesChange = (updatedFiles) => {
        onChange({ msg: data.value?.msg ?? '', files: updatedFiles })
    };
    const { files, handleFileUpload, addFile, handleFileRemove } = useFileUpload(data.value?.files || [], handleFilesChange);

    const [error, setError] = useState(false)
    const { t } = useTranslation('flow')
    useEffect(() => {
        data.required && onValidate(() => {
            if (!data.value?.msg?.trim() && data.value?.files.length === 0) {
                setError(true)
                return t(`${i18nPrefix}label`) + ' ' + t('required')
            }
            setError(false)
            return false
        })
        return () => onValidate(() => { })
    }, [data.value])

    const variableLabel = (variable: string) => {
        const [id, key] = variable.split('.');
        const source = flow.nodes.find(item => item.id === id)?.data;
        return (source?.name ?? id) + '/' + (key === 'result_images' ? t('node.tool.result_images.label') : key);
    };
    const validateFiles = validate => onVarEvent(async () => {
        for (const { variable } of data.value?.files ?? []) {
            if (!variable) continue;
            const error = isVarInFlow(nodeId, flow.nodes, variable, variableLabel(variable));
            if (error) return error;
        }
        return validate();
    });
    return (
        <div className='node-item mb-4 nodrag' data-key={data.key}>
            <div className="flex justify-between items-center">
                <Label className="flex items-center bisheng-label">
                    {t('messageContentVariable')}
                </Label>
                <Tag size="small" color="brand" className="">{data.key}</Tag>
            </div>
            <VarInput
                error={error}
                placeholder={t(`${i18nPrefix}placeholder`)}
                label={t(`${i18nPrefix}label`)}
                itemKey={data.key}
                nodeId={nodeId}
                paramItem={data}
                value={data.value?.msg}
                onUpload={handleFileUpload}
                onChange={handleInputChange}
                onVarEvent={validateFiles}
            >
                <div className="flex flex-wrap gap-2 p-2">
                    {files.map(file => <Tag key={file.variable ?? file.path} closable
                        closeLabel={t('removeFile')} onClose={() => handleFileRemove(file)}>
                        <Outlined.File />
                        {file.variable ? variableLabel(file.variable) : file.name}
                    </Tag>)}
                </div>
            </VarInput>
            <SelectVar nodeId={nodeId} itemKey={data.key} findInputFile="results"
                onSelect={(source, output) => {
                    const variable = source.id + '.' + output.value;
                    if (!files.some(file => file.variable === variable)) addFile({ variable });
                }}>
                <span className="mt-2 flex items-center gap-1 text-body-sm text-text-2">
                    <Outlined.File />{t('sendFile')}<Outlined.Down />
                </span>
            </SelectVar>
        </div>
    );
}

export const useFileUpload = (_files, onFilesChange) => {
    const [files, setFiles] = useState(_files);
    const current = useRef(_files);
    const update = next => {
        current.current = next;
        setFiles(next);
        onFilesChange?.(next);
    };
    const addFile = file => update([...current.current, file]);
    const [loading, setLoading] = useState(false);
    const { id: flowId } = useParams();

    // Handle file upload
    const handleFileUpload = () => {
        const input = document.createElement("input");
        input.type = "file";
        input.accept = "image/*,application/pdf,text/plain,application/vnd.openxmlformats-officedocument.wordprocessingml.document,application/vnd.openxmlformats-officedocument.presentationml.presentation,text/markdown,text/html,application/vnd.ms-excel,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet,application/msword,application/vnd.ms-powerpoint,.png,.jpg,.jpeg"; // Restrict to images
        input.style.display = "none";
        input.multiple = false;

        input.onchange = (e: Event) => {
            setLoading(true);

            const file = (e.target as HTMLInputElement).files?.[0];
            if (file) {
                uploadFileWithProgress(file, (progress) => {
                    console.log("Upload Progress:", progress);
                }, 'icon', '/api/v1/upload/workflow/' + flowId).then(res => {
                    setLoading(false);
                    addFile({ name: file.name, path: res.relative_path });
                }).catch(err => {
                    setLoading(false);
                    console.error("Upload error:", err);
                });
            }
        };

        input.click(); // Trigger file input
    };

    const handleFileRemove = item => update(current.current.filter(file => file !== item));

    return {
        files,
        addFile,
        loading,
        handleFileUpload,
        handleFileRemove,
    };
};
