// @ts-strict-ignore
import { Button, Select, Textarea, toast } from '@bisheng/ui';
import { Outlined } from "bisheng-icons";



import { Label } from "@/components/bs-ui/label";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { Sheet,SheetClose,SheetContent,SheetFooter,SheetHeader,SheetTitle } from "@/components/bs-ui/sheet";

import { runWorkflowNodeApi } from "@/controllers/API/workflow";
import { showApiError } from "@/controllers/request";
import { WorkflowNode } from "@/types/flow";
import { useRuntimeContext } from '@bisheng/chat';
import { createAssistantRuntimeContext, touchAssistantRuntimeContext, closeAssistantRuntimeContext } from '@/controllers/API/assistantRuntime';
import { AssistantRuntimeAttachments } from '@/components/bs-comp/appChat/AssistantRuntimeAttachments';
import { copyText } from "@/utils";

import { forwardRef,useEffect,useImperativeHandle,useState } from "react";
import { useTranslation } from "react-i18next";
import { useParams } from "react-router-dom";
import useFlowStore from "../flowStore";
import NodeLogo from "./NodeLogo";

interface Input {
    key: string,
    required: boolean,
    label: string,
    value: string,
    autoFill: boolean
}

export const ResultText = ({ title, value }: { title: string, value: any }) => {
    const [copyed, setCopied] = useState(false)
    const [text] = useState(() => {
        if (typeof value === 'object') {
            return JSON.stringify(value, null, 2)
        } else if (Array.isArray(value)) {
            return value.join('\n')
        } else {
            return value
        }
    })
    const handleCopy = (e) => {
        e.stopPropagation()

        setCopied(true)
        copyText(text)
        setTimeout(() => {
            setCopied(false)
        }, 2000)
    }

    return <div className="nowheel nodrag mb-2 rounded-md border bg-search-input text-sm shadow-sm" onKeyDown={e => e.stopPropagation()}>
        <div className="border-b px-2 flex justify-between items-center">
            <p className="truncate">{title}</p>
            {copyed ? <Outlined.Copied size={14} /> : <Outlined.Copy size={14} className="cursor-pointer min-w-3" onClick={handleCopy} />}
        </div>
        <textarea defaultValue={text} readOnly className="w-full min-h-28 p-2 block text-muted-foreground bg-gray-100 dark:bg-black outline-none" />
    </div>
}

// ref
export const RunTest = forwardRef((props, ref) => {
    const [open, setOpen] = useState(false)
    const [inputs, setInputs] = useState<Input[]>([])
    const [loading, setLoading] = useState(false)
    const [node, setNode] = useState<WorkflowNode>(null)

    const { t } = useTranslation('flow')
    const selectLabels = useSelectLabels()
    const [currentIndex, setCurrentIndex] = useState(0)
    const { id: workflow_id } = useParams();
    const getContext = useRuntimeContext({ identity: `${workflow_id}:${node?.id}:${open}`, debug: open && node?.type === 'agent',
        api: { create: () => createAssistantRuntimeContext({ workflow_id, node_id: node?.id, debug: true }), heartbeat: touchAssistantRuntimeContext, close: closeAssistantRuntimeContext }, onError: showApiError });

    useEffect(() => {
        if (!open) {
            setInputs([])
            setResults([])
        }
    }, [open])

    const runCache = useFlowStore(state => state.runCache)
    const setRunCache = useFlowStore(state => state.setRunCache)

    useImperativeHandle(ref, () => ({
        run: (node: WorkflowNode) => {
            setOpen(true)
            setNode(node)

            // 自动填充
            const appendAutoFillin = (param) => {
                // 预置问题自动填充
                const autoFill = /start_[a-zA-Z0-9]+\.preset_question/.test(param.key)
                if (autoFill) {
                    return { ...param, autoFill, value: param.label.split('/')[1] }
                } else {
                    const cache = runCache[node.id]
                    const value = cache?.[param.key] || ''
                    return { ...param, autoFill, value }
                }
            }
            /**
             * 遍历当前节点的项,找出要做节点运行入参的input or var的项
             */
            node.group_params.forEach((group) => {
                group.params.forEach((param) => {
                    if (param.test === 'input') { // 遍历value[] ,每一项作为一个test输入
                        if (node.type === "tool") {
                            return setInputs((prev) => {
                                return [...prev, appendAutoFillin({ key: param.label, required: false, label: param.label, value: '' })]
                            })
                        }
                        // if (param.type === 'code_input') {
                        // code_input类型特殊处理
                        return param.value.forEach(val => {
                            setInputs((prev) => {
                                return [...prev, appendAutoFillin({ key: val.key, required: false, label: val.key, value: '' })]
                            })
                        })
                    } else if (param.test === 'var') { // 提取value中的变量,每个变量作为一个test输入
                        let allVarInput = []
                        if (param.type === 'var_textarea') { // 从textarea提取变量
                            const regex = /{{#(.*?)#}}/g;
                            const parts = param.value.split(regex);
                            allVarInput = parts.reduce((res, part, index) => {
                                if (index % 2 === 1) {
                                    res.push(appendAutoFillin({ key: part, required: false, label: param.varZh?.[part] || part, value: '' }))
                                }
                                return res
                            }, [])
                        } else if (param.type === 'var_select') { // 从变量选择列表提取变量
                            allVarInput = [appendAutoFillin({ key: param.value, required: false, label: param.varZh?.[param.value] || param.value, value: '' })]
                        } else if (param.type === 'user_question') { // 从批量问题提取变量
                            allVarInput = param.value.map(part =>
                                (appendAutoFillin({ key: part, required: false, label: param.varZh?.[part] || part, value: '' }))
                            )
                        }

                        setInputs(prev => [...prev,
                        // 非本节点
                        ...allVarInput.filter(input => !input.key.startsWith(node.id))])
                    }
                })
            })

            // 去重
            setInputs(prev => [...new Map(prev.map(item => [item.key, item])).values()])
        }
    }));

    const [results, setResults] = useState<any[]>([])
    const handleRunClick = async () => {
        inputs.some(input => {
            if (input.required && !input.value) {
                toast.show({ type: "warning", message: String(`${input.label} ${t('required')}`) })
                return true
            }
        })

        // save cache
        const cacheData = inputs.reduce((res, input) => {
            res[input.key] = input.value
            return res
        }, {})
        setRunCache(node.id, cacheData)

        setLoading(true)
        setResults([])
        await runWorkflowNodeApi({
                node_input: inputs.reduce((result, input) => {
                    result[`${input.key}`] = input.value;
                    return result;
                }, {}),
                data: node,
                workflow_id,
                version_id: window.flow_version,
                context_id: node.type === 'agent' ? (await getContext()).context_id : undefined,
            }).then(res => {
                const result = res.map(el => TranslationName(el)) // .map(item => ({ title: item.key, text: item.value }))
                setCurrentIndex(0)
                setResults(result)
            }).catch(showApiError).finally(() => setLoading(false));
    }

    // 翻译变量名
    const TranslationName = (data) => {
        const toolMap = {}
        node.group_params.forEach(group => {
            group.params.forEach(param => {
                if (param.key === 'tool_list') {
                    // tool
                    param.value.forEach(el => {
                        toolMap[el.tool_key] = el.label
                    })
                }
            });
        });

        return data.map(item => {
            let label = ''
            if (['file', 'variable'].includes(item.type)) {
                const key = item.key.split('.')
                label = t(`node.${node.type}.${key[key.length - 1]}.label`)
            } else if (item.type === 'tool') {
                label = toolMap[item.key] || item.key
            } else {
                label = t(`node.${node.type}.${item.key}.label`)
            }
            return {
                title: label,
                type: item.type,
                text: item.value
            }
        })
        // const newData = data.reduce((res, item) => {
        //     if (item.type === 'variable') {
        //         const key = item.key.split('.')
        //         res[key[key.length - 1]] = item.value
        //     } else {
        //         res[item.key] = item.value
        //     }
        //     return res
        // }, {})
        // let result = [];
        // let hasKeys = []

        // return result
    }

    return (
        <Sheet open={open} onOpenChange={setOpen}>
            <SheetContent
                className="sm:max-w-96"
                onPointerDownOutside={(event) => {
                    event.preventDefault();
                }}
                onInteractOutside={(event) => {
                    event.preventDefault();
                }}
            >
                <SheetHeader>
                    <SheetTitle className="flex items-center p-2 text-md gap-2 font-normal">
                        {node && <NodeLogo type={node.type} colorStr={node.name} />}
                        {t('singleNodeRun')}
                    </SheetTitle>
                </SheetHeader>
                <div className="px-2 pt-2 pb-10 h-[calc(100vh-40px-var(--license-banner-h,0px))] overflow-y-auto bg-[#fff] dark:bg-[#303134]">
                    {inputs.map((input) => (
                        input.autoFill ? null : <div className="mb-2" key={input.key}>
                            <Label className="flex items-center bisheng-label mb-2">
                                {input.required && <span className="text-red-500">*</span>}
                                {input.label}
                            </Label>
                            <Textarea data-testid="flow-run-node-input" defaultValue={input.value} onChange={(e) => {
                                    setInputs((prev) =>
                                        prev.map((item) =>
                                            item.key === input.key ? { ...item, value: e.target.value } : item
                                        )
                                    );
                                }} textareaClassName={""} />
                        </div>
                    ))}

                    <Button className="w-full mb-2" disabled={loading} onClick={handleRunClick} data-testid="flow-run-node-submit">
                        {t('run')}
                    </Button>
                    {results.length !== 0 && <p className="mt-2 mb-3 text-sm font-bold" data-testid="flow-run-node-results">{t('runResults')}</p>}
                    {results.length > 1 && <div className="mb-2">
                        <Select
                            {...selectLabels}
                            options={results.map((_, index) => ({ value: String(index), label: t('roundRunResult', { index: index + 1 }) }))}
                            value={String(currentIndex)}
                            onChange={(val) => { if (val != null) setCurrentIndex(Number(val)) }}
                            aria-label={t('runResults')}
                            className="w-[180px]"
                        />
                    </div>}
                    {results[currentIndex]?.map((res, i) => (
                        res.type === 'assistant_files' ? <AssistantRuntimeAttachments key={i} files={res.text.map(file => ({ id: file.file_id, name: file.file_name, url: file.file_url, contentHash: file.content_hash, warning: file.warning, raw: file }))} /> : <ResultText key={res.text + i} title={res.title} value={res.text} />
                    ))}
                </div>
                <SheetFooter>
                    <SheetClose asChild>
                        {/* <Button type="submit">Save changes</Button> */}
                    </SheetClose>
                </SheetFooter>
            </SheetContent>
        </Sheet>
    )
})
