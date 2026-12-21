import { Button, cn } from "@bisheng/ui"
import { Outlined } from "bisheng-icons"
import { useTranslation } from "react-i18next"
import { useNavigate } from "react-router-dom"

import { STEP_KEYS, initialMaxStep, resumeIndex } from "@/pages/Onboarding/guideFlow"
import { StepMarker } from "@/pages/Onboarding/StepMarker"
import { useOnboardingState } from "@/pages/Onboarding/useOnboardingState"
import { LIST_FRAME, LoadFailed, Loading, ROW_HEIGHT, ROW_TONE } from "./shared"

/** Setup tab (AC-03): the guide's steps at a glance; a row opens the full-screen guide at that step. */
export function SetupPanel() {
    const { t } = useTranslation("onboarding")
    const navigate = useNavigate()
    const { state, error, refetch } = useOnboardingState()

    if (error && !state) return <LoadFailed onRetry={refetch} />
    if (!state) return <Loading />

    const completed = state.status === "completed"
    const currentStep = completed ? -1 : resumeIndex(state)
    const maxStep = initialMaxStep(state)

    return (
        <div className="pb-8" data-testid="setup-panel">
            <div className="flex min-h-8 items-center gap-4">
                <p className="flex-1 text-sm text-text-2">
                    {completed ? t("overview.completed") : t("overview.unfinished", { current: currentStep + 1, total: STEP_KEYS.length })}
                </p>
                {!completed && (
                    <Button onClick={() => navigate("/onboarding")} data-testid="setup-continue">
                        {currentStep === 0 ? t("overview.start") : t("overview.continue")}
                    </Button>
                )}
            </div>
            <ol className={cn("mt-4 overflow-hidden", LIST_FRAME)}>
                {STEP_KEYS.map((key, index) => {
                    const locked = index > maxStep
                    return (
                        <li key={key}>
                            <button
                                type="button"
                                disabled={locked}
                                aria-current={index === currentStep ? "step" : undefined}
                                onClick={() => navigate(`/onboarding?step=${key}`)}
                                className={cn(
                                    "flex w-full items-center px-4 text-left text-sm -outline-offset-2 disabled:cursor-default",
                                    ROW_HEIGHT,
                                    ROW_TONE[index % 2],
                                    !locked && "hover:bg-fill-2",
                                )}
                                data-testid={`setup-step-${key}`}
                            >
                                <span className="w-10 shrink-0">
                                    <StepMarker index={index} done={completed || index < maxStep} current={index === currentStep} />
                                </span>
                                <span className={cn("w-40 shrink-0 truncate pr-4 font-medium", locked ? "text-text-3" : "text-text-1")}>{t(`steps.${key}.title`)}</span>
                                <span className={cn("min-w-0 flex-1 truncate", locked ? "text-text-3" : "text-text-2")}>{t(`steps.${key}.desc`)}</span>
                                {!locked && <Outlined.Right className="size-4 shrink-0 text-text-3" />}
                            </button>
                        </li>
                    )
                })}
            </ol>
        </div>
    )
}
