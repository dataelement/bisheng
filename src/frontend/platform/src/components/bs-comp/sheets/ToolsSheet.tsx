// @ts-strict-ignore
import { Button, SearchInput } from '@bisheng/ui';
import { Outlined } from "bisheng-icons";

import { Accordion } from "@/components/bs-ui/accordion";


import { Sheet,SheetContent,SheetTitle,SheetTrigger } from "@/components/bs-ui/sheet";
import { getToolsApi } from "@/controllers/API/tools";
import { useMcpRefrensh } from "@/pages/BuildPage/tools";
import ToolItem from "@/pages/BuildPage/tools/ToolItem";
import { CpuIcon,Star } from "lucide-react";
import { useEffect,useMemo,useState } from "react";
import { useTranslation } from "react-i18next";

export default function ToolsSheet({ select, onSelect, children, view }: {
    select: React.ComponentProps<typeof ToolItem>['select'];
    onSelect: React.ComponentProps<typeof ToolItem>['onSelect'];
    children: React.ReactNode;
    view?: 'summary';
}) {
    const { t } = useTranslation()
    const [type, setType] = useState('default') // default custom

    const [keyword, setKeyword] = useState('')
    const [allData, setAllData] = useState([])


    const loadMData = () => {
        getToolsApi(type, { view }).then(res => {
            setAllData(res)
            setKeyword('')
        })
    }
    useEffect(() => {
        loadMData()
    }, [type, view])

    const options = useMemo(() => {
        return allData.filter((el) => {
            // 搜索范围：工具名称、工具描述、工具api名称、工具api描述
            const targetStr = `${el.name}-${el.description}-${el.children?.map((el) => el.name + el.desc).join("-") || ''}`
            return targetStr.toLowerCase().includes(keyword.toLowerCase());
        });
    }, [keyword, allData])

    const { loading, refresh } = useMcpRefrensh()
    return (
        <Sheet onOpenChange={open => !open && setKeyword('')}>
            <SheetTrigger asChild>
                {children}
            </SheetTrigger>
            <SheetContent className="w-[1000px] sm:max-w-[1000px]" data-testid="tools-sheet">
                <div className="flex h-full" onClick={e => e.stopPropagation()}>
                    <div className="w-fit p-6">
                        <SheetTitle>{t('build.addTool')}</SheetTitle>
                        <SearchInput placeholder={t('build.search')} onChange={(e) => setKeyword(e.target.value)} className={"mt-6"} />
                        <div className="mt-4">
                            <div
                                className={`flex items-center gap-2 px-4 py-2 rounded-md cursor-pointer hover:bg-muted-foreground/10 transition-all duration-200 ${type === 'default' && 'bg-muted-foreground/10'}`}
                                onClick={() => setType('default')}
                            >
                                <Outlined.PeopleRound />
                                <span>{t('tools.builtinTools')}</span>
                            </div>
                            <div
                                className={`flex items-center gap-2 px-4 py-2 rounded-md cursor-pointer hover:bg-muted-foreground/10 transition-all duration-200 mt-1 ${type === 'custom' && 'bg-muted-foreground/10'}`}
                                onClick={() => setType('custom')}
                            >
                                <Star />
                                <span>{t('tools.customTools')}</span>
                            </div>
                            <div
                                className={`mt-1 flex cursor-pointer items-center gap-2 rounded-md px-4 py-2 transition-all duration-200 hover:bg-muted-foreground/10 ${type === "mcp" && "bg-muted-foreground/10"
                                    }`}
                                onClick={() => setType("mcp")}
                            >
                                <CpuIcon />
                                <span>{t('tools.mcpTools')}</span>
                            </div>
                        </div>
                    </div>
                    <div className="flex-1 bg-background-main p-5 pt-12 h-full overflow-auto scrollbar-hide">
                        <div className="mb-4">
                            {type === 'custom' && <Button className="mt-4" onClick={() => window.open(__APP_ENV__.BASE_URL + "/build/tools?c=api")}>
                                {t('create')}{t("tools.createCustomTool")}
                            </Button>}
                            {type === 'mcp' && <Button className="mt-4" onClick={() => window.open(__APP_ENV__.BASE_URL + "/build/tools?c=mcp")}>
                                {t("tools.addMcpServer")}
                            </Button>}
                            {type === 'mcp' && <Button variant="outlined" loading={loading} className="mt-4 ml-4" onClick={async () => {
                                    await refresh()
                                    loadMData()
                                }} color="default">
                                {t("tools.refresh")}
                            </Button>}
                        </div>
                        <Accordion type="single" collapsible className="w-full">
                            {
                                options.length ? options.map(el => (
                                    <ToolItem
                                        key={el.id}
                                        type={type === 'default' ? '' : type}
                                        select={select}
                                        data={el}
                                        onSelect={onSelect}
                                    ></ToolItem>
                                )) : <div className="pt-40 text-center text-sm text-muted-foreground mt-2">
                                    {t('build.empty')}
                                </div>
                            }
                        </Accordion>
                    </div>
                </div>
            </SheetContent>
        </Sheet>
    );

};
