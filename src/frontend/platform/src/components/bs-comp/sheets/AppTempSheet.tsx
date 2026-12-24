// @ts-strict-ignore
import { ArrowUpRight } from 'lucide-react';
import { Button, SearchInput } from '@bisheng/ui';
import { FlowIcon, HelperIcon } from "@/components/bs-icons/app";
import { readTempsDatabase } from "@/controllers/API";
import { showApiError } from "@/controllers/request";
import { AppType, AppTypeToNum } from "@/types/app";
import { useContext, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { locationContext } from "@/contexts/locationContext";

import { Sheet, SheetContent, SheetDescription, SheetTitle, SheetTrigger } from "../../bs-ui/sheet";
import CardComponent from "../cardComponent";
import AppAvator from "../cardComponent/avatar";
import { HostedAppGuide } from "./HostedAppGuide";

/** 应用模板选择 */
export default function AppTempSheet({ children, onCustomCreate, onSelect }) {
    const [open, setOpen] = useState(false)
    const [type, setType] = useState<AppType>(AppType.FLOW)
    // Hosted apps are not a template category; selecting one shows its guide (F001).
    const [hostedSelected, setHostedSelected] = useState(false)
    const { appConfig } = useContext(locationContext)
    const { t } = useTranslation('flow')
    const createDesc = useMemo(() => {
        const descs = {
            [AppType.ASSISTANT]: {
                title: t('customAssistant'),
                desc: <>
                    <p>{t('createAppWithNoCode')}</p>
                    <p>{t('assistantCanUseSkillsAndTools')}</p>
                </>
            },
            [AppType.FLOW]: {
                title: t('customWorkflow'),
                desc: t('simpleNodeOrchestration')
            }
        }
        return descs[type]
    }, [type, t])

    const [keyword, setKeyword] = useState(' ')
    const [templates, setTemplates] = useState([]);
    const generation = useRef(0);

    useEffect(() => {
        const reset = () => { ++generation.current; setTemplates([]); setOpen(false); };
        window.addEventListener('bisheng:management-scope-changed', reset);
        return () => window.removeEventListener('bisheng:management-scope-changed', reset);
    }, []);

    useEffect(() => {
        const request = ++generation.current;
        setTemplates([]);
        setKeyword('');
        if (!open) return;
        readTempsDatabase(type).then(res => {
            if (request === generation.current) setTemplates(res);
        }).catch(error => {
            if (request === generation.current) showApiError(error);
        });
        const invalidate = () => { ++generation.current; };
        return invalidate;
    }, [type, open])

    const options = useMemo(() => {
        return templates.filter(el => el.name.toLowerCase().includes(keyword.toLowerCase()))
    }, [keyword, templates])

    return <Sheet open={open} onOpenChange={(next) => { setOpen(next); if (!next) setHostedSelected(false) }}>
        <SheetTrigger asChild>
            {children}
        </SheetTrigger>
        <SheetContent className="sm:min-w-[966px] ">
            <div className="app-sheet flex h-full" onClick={e => e.stopPropagation()}>
                <div className="w-fit p-6 overflow-y-auto scrollbar-hide">
                    <SheetTitle>{t('appTemplate')}</SheetTitle>
                    <SheetDescription>{t('chooseTemplateOrCreateBlank')}</SheetDescription>
                    <SearchInput value={keyword} placeholder={t('search')} onChange={(e) => setKeyword(e.target.value)} className={"my-6"} disabled={hostedSelected} />
                    {/* type */}
                    <div className="mt-4">
                        <div
                            className={`flex items-center gap-2 px-4 py-2 rounded-md cursor-pointer hover:bg-muted-foreground/10 transition-all duration-200 mb-2 ${!hostedSelected && type === AppType.FLOW && 'bg-muted-foreground/10'}`}
                            onClick={() => { setType(AppType.FLOW); setHostedSelected(false) }}
                            data-testid="app-template-type-workflow"
                        >
                            <FlowIcon />
                            <span>{t('workflow')}</span>
                        </div>
                        <div
                            className={`flex items-center gap-2 px-4 py-2 rounded-md cursor-pointer hover:bg-muted-foreground/10 transition-all duration-200 mb-2 ${!hostedSelected && type === AppType.ASSISTANT && 'bg-muted-foreground/10'}`}
                            onClick={() => { setType(AppType.ASSISTANT); setHostedSelected(false) }}
                            data-testid="app-template-type-assistant"
                        >
                            <HelperIcon />
                            <span>{t('assistant')}</span>
                        </div>
                    </div>
                    {/* Hosted app: not a template category. Selecting it explains the
                        "write your own code and deploy it" path on the right, with the
                        tutorial one click away (F001), instead of leaving the sheet. */}
                    <div className="mt-4 pt-4 border-t border-border w-[210px]">
                        <div
                            role="button"
                            tabIndex={0}
                            aria-pressed={hostedSelected}
                            className={`group flex flex-col gap-1.5 px-4 py-3 rounded-lg cursor-pointer border transition-all hover:border-primary/60 hover:bg-primary/5 ${hostedSelected ? 'border-solid border-primary bg-primary/5' : 'border-dashed border-border'}`}
                            onClick={() => setHostedSelected(true)}
                            onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setHostedSelected(true) } }}
                        >
                            <div className="flex items-center gap-2 text-sm font-medium">
                                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-primary shrink-0">
                                    <rect x="3" y="4" width="18" height="16" rx="2" />
                                    <polyline points="8 9 11 12 8 15" />
                                    <line x1="14" y1="15" x2="16" y2="15" />
                                </svg>
                                <span>{t('hostedApp')}</span>
                            </div>
                            <span className="text-xs text-muted-foreground leading-snug">{t('hostedAppDesc')}</span>
                            <span className="text-xs font-medium text-primary group-hover:underline">{t('hostedAppLearnHow')} →</span>
                        </div>
                        <Button variant="outlined" color="primary"
                            className="mt-2 h-auto w-full flex-col items-start gap-1.5 whitespace-normal rounded-lg border-primary bg-primary/5 px-4 py-3 text-left"
                            data-testid="app-template-type-external"
                            onClick={() => {
                                setHostedSelected(false)
                                setOpen(false)
                                onCustomCreate(AppType.EXTERNAL)
                            }}>
                            <span className="flex items-center gap-2 text-sm font-medium">
                                <ArrowUpRight className="size-4" aria-hidden="true" />
                                {t('externalApp')}
                            </span>
                            <span className="text-xs text-muted-foreground leading-snug">{t('externalAppDesc')}</span>
                        </Button>
                    </div>
                </div>
                <div className="flex-1 min-w-[696px] bg-[#fff] dark:bg-[#030712] p-5 pt-12 h-full flex flex-wrap gap-1.5 overflow-y-auto scrollbar-hide content-start">
                    {hostedSelected ? <HostedAppGuide runtimeEnabled={!!appConfig.appRuntimeEnabled} /> : <>
                    <CardComponent
                        id={0}
                        type="sheet"
                        data={null}
                        title={createDesc.title}
                        description={createDesc.desc}
                        testId="app-template-blank"
                        onClick={() => { onCustomCreate(type); setOpen(false) }}
                    ></CardComponent>
                    {
                        options.map((flow, i) => (
                            <CardComponent key={i}
                                id={i + 1}
                                data={flow}
                                logo={<AppAvator id={flow.name} flowType={AppTypeToNum[type]} url={flow.logo} />}
                                title={flow.name}
                                description={flow.description}
                                type="sheet"
                                footer={null}
                                onClick={() => { onSelect(type, flow.id); setOpen(false) }}
                            />
                        ))
                    }
                    </>}
                </div>
            </div>
        </SheetContent>
    </Sheet>
};
