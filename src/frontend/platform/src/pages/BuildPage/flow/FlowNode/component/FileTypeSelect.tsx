import { Label } from "@/components/bs-ui/label";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { Select, Tooltip } from "@bisheng/ui";

import { locationContext } from "@/contexts/locationContext";
import {
    fileAcceptToInputAccept,
    normalizeFileAccept,
    type UploadFileKind,
} from "@/util/fileAcceptUtils";
import { useContext, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";

interface FileTypeSelectProps {
    data: {
        label: string;
        value: UploadFileKind[] | 'all' | 'file' | 'image' | string;
    };
    onChange: (value: UploadFileKind[]) => void;
    i18nPrefix?: string;
}

function FileExtensions({ kind }: { kind: UploadFileKind }) {
    const [clipped, setClipped] = useState(false);
    const formats = fileAcceptToInputAccept([kind]).toLowerCase().replaceAll('.', '').replaceAll(',', ', ');

    return (
        <Tooltip content={formats} side="right" disabled={!clipped}>
            <span
                className="block truncate"
                onPointerEnter={({ currentTarget }) => setClipped(currentTarget.scrollWidth > currentTarget.clientWidth)}
            >
                {formats}
            </span>
        </Tooltip>
    );
}

export default function FileTypeSelect({ data, onChange, i18nPrefix }: FileTypeSelectProps) {
    const { appConfig } = useContext(locationContext);
    const mediaEnabled = !!appConfig.enableMediaUpload;
    const { t } = useTranslation('flow');

    const [kinds, setKinds] = useState<UploadFileKind[]>(() =>
        normalizeFileAccept(data.value, { mediaEnabled }),
    );

    useEffect(() => {
        setKinds(normalizeFileAccept(data.value, { mediaEnabled }));
    }, [data.value, mediaEnabled]);

    const selectLabels = useSelectLabels();

    const options = useMemo(() => {
        const types: UploadFileKind[] = ['file', 'image'];
        if (mediaEnabled) types.push('media');
        return types.map(value => ({
            value,
            label: t(value === 'file' ? 'document' : value),
            description: <FileExtensions kind={value} />,
        }));
    }, [mediaEnabled, t]);

    const handleChange = (values: (string | number)[]) => {
        const next = values.map(String) as UploadFileKind[];
        setKinds(next);
        onChange(next);
    };

    const label = i18nPrefix ? t(`${i18nPrefix}label`) : data.label;

    return (
        <div className='node-item flex gap-4 items-center mb-4'>
            <Label className="bisheng-label min-w-28">
                {label}
            </Label>
            <Select
                {...selectLabels}
                multiple
                options={options}
                value={kinds}
                onChange={handleChange}
                placeholder={t('noFileTypesSelected')}
                aria-label={label}
                className="nodrag min-w-0 flex-1"
            />
        </div>
    );
}
