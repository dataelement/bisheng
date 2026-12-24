"use client"

import { mountChart, parseChartOption } from "@bisheng/diagram-runtime"
import { Copy } from "lucide-react"
import { useEffect, useMemo, useRef, useState } from "react"
import { Button } from "~/components/ui"
import { copyText } from "~/utils"
import { loadScript } from "./Mermaid"
import { useLocalize, useScrollRevealRef } from "~/hooks"

export default function ECharts({ option }: { option: string }) {
    const [preferredMode, setMode] = useState<"chart" | "code">("chart")
    const parsed = useMemo(() => parseChartOption(option), [option])
    const [echartsLib, setEchartsLib] = useState<unknown>(null)
    const [failed, setFailed] = useState<unknown>(null)
    const sourceOnly = !parsed || failed === parsed
    const mode = sourceOnly ? "code" : preferredMode
    const domRef = useRef<HTMLDivElement>(null)
    const containerRef = useRef<HTMLDivElement>(null)
    const localize = useLocalize();
    const codeRef = useRef<HTMLElement>(null)
    const codeScrollRevealRef = useScrollRevealRef<HTMLPreElement>()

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
            await copyText(codeRef.current ?? option)
            setCopySuccess(true)
            setTimeout(() => setCopySuccess(false), 2000)
        } catch (error) {
            console.error("Copy failed:", error)
        }
    }

    return (
        <div className="w-full my-3" ref={containerRef}>
            <div className="shadow-sm rounded-lg bg-muted overflow-hidden">
                {/* 头部切换按钮 */}
                <div className="flex items-center justify-between p-2 relative z-10 bg-muted">
                    <div className="flex gap-1 bg-background rounded-md">
                        <Button
                            disabled={sourceOnly} onClick={() => setMode("chart")}
                            variant={mode === "chart" ? "default" : "ghost"}
                            className="text-xs h-8"
                        >
                            {localize('com_ui_chart')}
                        </Button>
                        <Button
                            onClick={() => setMode("code")}
                            variant={mode === "code" ? "default" : "ghost"}
                            className="text-xs h-8"
                        >
                            {localize('com_ui_code')}
                        </Button>
                    </div>
                    {mode === "code" && (
                        <div className="flex items-center">
                            <Button onClick={handleCopy} variant="ghost" className="text-xs h-8">
                                <Copy size={16} />
                                {copySuccess ? localize('com_ui_duplicated') : localize('com_ui_duplicate')}
                            </Button>
                        </div>
                    )}
                </div>

                {/* 内容区域 */}
                <div className="">
                    {!echartsLib && mode === "chart" && (
                        <div className="flex items-center justify-center h-[400px] text-muted-foreground">loading...</div>
                    )}
                    <div ref={domRef} style={{ height: 400 }} className={mode === "chart" && echartsLib ? "block" : "hidden"} />
                    <div className={mode === "code" ? "block relative" : "hidden"}>
                        <pre ref={codeScrollRevealRef} className="p-4 overflow-x-auto text-sm leading-relaxed max-h-[500px] overflow-y-auto scrollbar-on-scroll mt-0 bg-transparent">
                            <code ref={codeRef} className="text-slate-500 font-mono whitespace-pre-wrap break-words">{codeStr}</code>
                        </pre>
                    </div>
                </div>
            </div>
        </div>
    )
}
