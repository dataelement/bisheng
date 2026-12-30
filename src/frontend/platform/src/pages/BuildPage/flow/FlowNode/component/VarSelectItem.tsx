// @ts-strict-ignore
import { Label } from "@/components/bs-ui/label";
import { AppHint as QuestionTooltip } from "@/pages/BuildPage/components/AppHint";
import { isVarInFlow,updateVariableName } from "@/util/flowUtils";
import { Tag } from "@bisheng/ui";
import { Outlined } from "bisheng-icons";

import React,{ useCallback,useEffect,useState } from "react";
import { useTranslation } from "react-i18next";
import useFlowStore from "../../flowStore";
import { useUpdateVariableState } from "../flowNodeStore";
import SelectVar from "./SelectVar";

export const valueToOutput = (newValues, varZh) => {
    return newValues.map(el => {
        const labelName = varZh[el];
        return {
            key: el.split('.')[1].replace('#', '_'),
            label: labelName.split('/')[1]
        };
    });
};

export default function VarSelectItem({ nodeId, data: paramItem, inputFilePathsOnly = false, onChange, onOutPutChange, onValidate, onVarEvent, i18nPrefix }) {
    const [value, setValue] = React.useState(() => paramItem.value || []);
    const [error, setError] = React.useState(false);
    const { t } = useTranslation('flow')

    const updateValue = (newValues) => {
        if (paramItem.linkage) {
            const outputVar = valueToOutput(newValues, paramItem.varZh || {});
            onOutPutChange(paramItem.linkage, outputVar);
        }
        setValue(newValues);
        onChange(newValues);
    };

    const handleDelete = (val) => updateValue(value.filter(el => el !== val));
    const handleChange = (item, v) => {
        const itemVar = `${item.id}.${v.value}`;
        if (!value.includes(itemVar)) {
            if (!paramItem.varZh) paramItem.varZh = {}; // 确保 paramItem.varZh 已初始化
            paramItem.varZh[itemVar] = `${item.name}/${v.label}`;
            const newValues = [...value, itemVar];
            updateValue(newValues);
        }
    };

    const handleVarChange = useCallback((checked, items) => {
        const newValues = value.filter(el => !items.some(({ node, variable }) => `${node.id}.${variable.value}` === el));
        if (!checked) return updateValue(newValues);

        items.map(({ node, variable }) => {
            const itemVar = `${node.id}.${variable.value}`;
            if (!paramItem.varZh) paramItem.varZh = {};
            paramItem.varZh[itemVar] = `${node.name}/${variable.label}`;
            newValues.push(itemVar);
        })
        updateValue(newValues);
    }, [value]);

    useEffect(() => {
        paramItem.required && onValidate(() => {
            if (!paramItem.value.length) {
                setError(true)
                return t(`${i18nPrefix}label`) + ' ' + t('required')
            }
            setError(false)
            return false
        })
        return () => onValidate(() => { })
    }, [paramItem.value])


    // 校验变量是否可用
    const { flow } = useFlowStore();
    const [errorKeys, setErrorKeys] = useState<string[]>([])
    const validateVarAvailble = () => {
        let error = ''
        const _errorKeys = []
        value.map(key => {
            const _error = isVarInFlow(nodeId, flow.nodes, key, paramItem.varZh?.[key]);
            if (_error) {
                _errorKeys.push(key)
                error = _error
            }
        })
        setErrorKeys(_errorKeys)
        return Promise.resolve(error);
    };
    useEffect(() => {
        onVarEvent && onVarEvent(validateVarAvailble);
        return () => onVarEvent && onVarEvent(() => { });
    }, [paramItem, value]);

    // Update Preset Questions
    const [_, forceUpdate] = useState(false)
    const [updateVariable] = useUpdateVariableState()
    useEffect(() => {
        if (!paramItem.varZh) return // No variables, no processing
        if (!updateVariable) return
        const { action } = updateVariable
        if (action === 'd') {
            // delete paramItem.varZh[key]
            // const newValues = paramItem.value.filter(el => el !== key)
            // setValue(newValues);
            // onChange(newValues);
        } else if (action === 'u') {
            updateVariableName(paramItem, updateVariable)
            forceUpdate(!_)
        }
    }, [updateVariable])

    return <div className='node-item mb-4' data-key={paramItem.key}>
        <div className="flex justify-between items-center">
            <Label className="flex items-center bisheng-label">
                {paramItem.required && <span className="text-red-500">*</span>}
                {t(`${i18nPrefix}label`)}
                {paramItem.help && <QuestionTooltip content={t(`${i18nPrefix}help`)} />}
            </Label>
            <Tag size="small" color="brand" className="">{paramItem.key}</Tag>
        </div>
        <SelectVar nodeId={nodeId} itemKey={paramItem.key} findInputFile={inputFilePathsOnly ? 'path' : paramItem.key === 'image_refs' ? 'references' : false} multip value={value} onSelect={handleChange} onCheck={handleVarChange}>
            <div className={`${error && 'border-red-500'} no-drag nowheel mt-2 group flex min-h-9 w-full items-center justify-between whitespace-nowrap rounded-md border border-input bg-search-input px-3 py-1 text-sm shadow-sm ring-offset-background placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring disabled:cursor-not-allowed disabled:opacity-50 [&>span]:line-clamp-1 data-[placeholder]:text-gray-400`}>
                <div className="flex flex-wrap size-full max-h-32 overflow-y-auto">
                    {value.length ? value.map(item => <span key={item} className="inline-flex max-w-full" onPointerDown={(e) => e.stopPropagation()}>
                        <Tag size="small" color={errorKeys.includes(item) ? "danger" : "brand"} className="m-[2px] select-none whitespace-nowrap">
                            <span className="inline-flex items-center gap-1 whitespace-nowrap">
                                {paramItem.varZh?.[item]}
                                <Outlined.Close className="h-3 w-3 shrink-0" onClick={(e) => { e.stopPropagation(); handleDelete(item); }} />
                            </span>
                        </Tag>
                    </span>
                    ) : <span className="text-gray-400 mt-0.5">{t(`${i18nPrefix}placeholder`)}</span>}
                </div>
                <Outlined.Down className="h-5 w-5 min-w-5 opacity-80 group-data-[state=open]:rotate-180" />
            </div>
        </SelectVar>
    </div>
};


// 单选
export function VarSelectSingleItem({ nodeId, data: paramItem, onChange, onValidate, onVarEvent, i18nPrefix }) {
    const [value, setValue] = React.useState(paramItem.value)
    const { t } = useTranslation('flow')

    const handleChange = (item, v) => {
        // [nodeId.xxx]
        const itemKey = `${item.id}.${v.value}`
        const itemLabel = `${item.name}/${v.label}`
        if (value.key === itemKey) return
        // varZh  {nodeId.xxx: '中文'}
        if (paramItem.varZh) {
            paramItem.varZh[itemKey] = itemLabel
        } else {
            paramItem.varZh = { [itemKey]: itemLabel }
        }
        setValue(itemKey)
        onChange(itemKey)
    }

    const [error, setError] = React.useState(false)
    useEffect(() => {
        paramItem.required && onValidate(() => {
            if (!paramItem.value) {
                setError(true)
                return t(`${i18nPrefix}label`) + t('required')
            }
            setError(false)
            return false
        })
        return () => onValidate(() => { })
    }, [paramItem.value])

    // 校验变量是否可用
    const { flow } = useFlowStore();
    const validateVarAvailble = () => {
        const error = isVarInFlow(nodeId, flow.nodes, value, paramItem.varZh?.[value])
        error && setError(true)
        return Promise.resolve(error);
    };
    useEffect(() => {
        onVarEvent && onVarEvent(validateVarAvailble);
        return () => onVarEvent && onVarEvent(() => { });
    }, [paramItem, value]);

    // Update Preset Questions
    const [_, forceUpdate] = useState(false)
    const [updateVariable] = useUpdateVariableState()
    useEffect(() => {
        if (!paramItem.varZh) return // No variables, no processing
        if (!updateVariable) return
        const { action } = updateVariable
        if (action === 'd') {
            // delete paramItem.varZh[key]
            // setValue('')
            // onChange('')
        } else if (action === 'u') {
            updateVariableName(paramItem, updateVariable)
            forceUpdate(!_)
        }
    }, [updateVariable])

    return <div className='node-item mb-4' data-key={paramItem.key}>
        <div className="flex justify-between items-center">
            <Label className="flex items-center bisheng-label">
                {paramItem.required && <span className="text-red-500">*</span>}
                {t(`${i18nPrefix}label`)}
                {paramItem.help && <QuestionTooltip content={t(`${i18nPrefix}help`)} />}
            </Label>
            {/* <Badge variant="outline" className="bg-[#E6ECF6] text-[#2B53A0]">{data.key}</Badge> */}
        </div>
        <SelectVar nodeId={nodeId} itemKey={paramItem.key} onSelect={handleChange}>
            <div className={`${error && 'border-red-500'} no-drag nowheel mt-2 group flex h-9 w-full items-center justify-between whitespace-nowrap rounded-md border border-input bg-search-input px-3 py-1 text-sm shadow-sm ring-offset-background placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring disabled:cursor-not-allowed disabled:opacity-50 [&>span]:line-clamp-1 data-[placeholder]:text-gray-400`}>
                <div className="flex flex-wrap truncate">
                    {value ? paramItem.varZh?.[value] : <span className="text-gray-400">{t(`${i18nPrefix}placeholder`)}</span>}
                </div>
                <Outlined.Down className="h-5 w-5 min-w-5 opacity-80 group-data-[state=open]:rotate-180" />
            </div>
        </SelectVar>
    </div>
};
