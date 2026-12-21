import { Button } from '@bisheng/ui';
import { TitleIconBg } from "@/components/bs-comp/cardComponent";
import ToolsSheet from "@/components/bs-comp/sheets/ToolsSheet";
import { ToolIcon } from "@/components/bs-icons";

import { CircleMinus } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";

export default function ToolItem({ data, onChange, i18nPrefix }) {
    // { key: string, label: string }[]
    const [value, setValue] = useState(() => data.value.map(el => ({ id: el.key, name: el.label })))
    const { t } = useTranslation('flow')

    return <div>
        <div>
            {value.map((tool) => (
                <div
                    key={tool.id}
                    className="group mt-2 flex cursor-pointer items-center justify-between"
                >
                    <div className="flex items-center gap-2">
                        <TitleIconBg id={tool.id} className="h-6 w-6">
                            <ToolIcon />
                        </TitleIconBg>
                        <p className="text-sm truncate w-60">{tool.name}</p>
                    </div>
                    <CircleMinus
                        className="w-4 h-4 hidden text-primary group-hover:block"
                        onClick={() => {
                            const newValue = value.filter((t) => t.id !== tool.id)
                            setValue(newValue)
                            onChange(newValue.map(el => ({ key: el.id, label: el.name })))
                        }}
                    />
                </div>
            ))}
        </div>
        <ToolsSheet view="summary" select={value} onSelect={(val) => {
            val.name = val.is_preset === 1 ? t(`tools.${val.tool_key}.name`, { ns: 'tool' }) : val.name
            const newValue = [...value, val]
            setValue(newValue)
            onChange(newValue.map(el => ({ key: el.id, label: el.name, tool_key: el.tool_key })))
        }}>
            <Button onClick={() => { }} variant="outlined" className="border-primary text-primary mt-2" color="default">
                {t(`${i18nPrefix}label`)}
            </Button>
        </ToolsSheet>
    </div>
};
