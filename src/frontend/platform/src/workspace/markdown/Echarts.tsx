import { Button } from '@bisheng/ui';

import { mountChart, parseChartOption } from "@bisheng/diagram-runtime"
import { Copy } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"
import { useTranslation } from "react-i18next"
import { LoadingState } from "@/components/bs-icons/loading/LoadingState"

import { copyText } from "@/utils"
import { loadScript } from "./Mermaid"

export default function ECharts({ option }: { option: string }) {
    const { t } = useTranslation("shared")
    const [preferredMode, setMode] = useState<"chart" | "code">("chart")
    const parsed = useMemo(() => parseChartOption(option), [option])
    const [echartsLib, setEchartsLib] = useState<unknown>(null)
    const [failed, setFailed] = useState<unknown>(null)
    const sourceOnly = !parsed || failed === parsed
    const mode = sourceOnly ? "code" : preferredMode
    const domRef = useRef<HTMLDivElement>(null)
    const containerRef = useRef<HTMLDivElement>(null)

    useEffect(() => {
        if (!parsed || echartsLib) return
        let active = true
        loadScript("echarts")
            .then(library => { if (active) setEchartsLib(library) })
            .catch(() => { if (active) setFailed(parsed) })
        return () => { active = false }
    }, [parsed, echartsLib])

    useEffect(() => {
        if (mode !== "chart" || !parsed || !echartsLib || !domRef.current) return
        try {
            const chart = mountChart(echartsLib, domRef.current, parsed)
            const resize = () => chart.resize()
            const observer = typeof ResizeObserver === "undefined" ? undefined : new ResizeObserver(resize)
            if (containerRef.current) observer?.observe(containerRef.current)
            window.addEventListener("resize", resize)
            return () => {
                observer?.disconnect()
                window.removeEventListener("resize", resize)
                chart.dispose()
            }
        } catch {
            setFailed(parsed)
        }
    }, [parsed, echartsLib, mode])

    useEffect(() => {
        const parentNode = document.querySelector(".bisheng-message")
        if (parentNode && containerRef.current) {
            containerRef.current.style.width = `${parentNode.clientWidth - 60}px`
        }
    }, [])

    const codeStr = useMemo(() => {
        try {
            return JSON.stringify(JSON.parse(option), null, 2)
        } catch {
            return option
        }
    }, [option])

    const [copySuccess, setCopySuccess] = useState(false)
    const handleCopy = async () => {
        try {
            await copyText(option)
            setCopySuccess(true)
            setTimeout(() => setCopySuccess(false), 2000)
        } catch (error) {
            console.error("Copy failed:", error)
        }
    }

    return (
        <div className="my-3 -ml-3.5" ref={containerRef}>
            <div className="shadow-sm rounded-lg bg-muted overflow-hidden">
                {/* Chart and code view controls. */}
                <div className="flex items-center justify-between p-2 relative z-10 bg-muted">
                    <div className="flex gap-1 bg-background rounded-md">
                        <Button disabled={sourceOnly} onClick={() => setMode("chart")} variant={mode === "chart" ? "default" : "ghost"} className="text-xs h-8">
                            {t("app_chat.chart")}
                        </Button>
                        <Button onClick={() => setMode("code")} variant={mode === "code" ? "default" : "ghost"} className="text-xs h-8">
                            {t("app_chat.code")}
                        </Button>
                    </div>
                    {mode === "code" && (
                        <div className="flex items-center">
                            <Button onClick={handleCopy} variant="text" className="text-xs h-8" color="default">
                                <Copy size={16} />
                                {t(copySuccess ? "app_chat.copied" : "app_chat.copy")}
                            </Button>
                        </div>
                    )}
                </div>

                {/* Active chart or source view. */}
                <div className="">
                    {!echartsLib && mode === "chart" && (
                        <LoadingState branded={false} className="h-[400px]" />
                    )}
                    <div ref={domRef} style={{ height: 400 }} className={mode === "chart" && echartsLib ? "block" : "hidden"} />
                    <div className={mode === "code" ? "block relative" : "hidden"}>
                        <pre className="p-4 overflow-x-auto text-sm leading-relaxed max-h-[500px] overflow-y-auto mt-0 bg-transparent">
                            <code className="text-slate-500 font-mono whitespace-pre-wrap break-words">{codeStr}</code>
                        </pre>
                    </div>
                </div>
            </div>
        </div>
    )
}
