import { Button, cn } from "@bisheng/ui"
import { Outlined } from "bisheng-icons"
import { useTranslation } from "react-i18next"
import { useNavigate } from "react-router-dom"

import { STEP_KEYS, initialMaxStep, resumeIndex } from "@/pages/Onboarding/guideFlow"
import { StepMarker } from "@/pages/Onboarding/StepMarker"
import { useOnboardingState } from "@/pages/Onboarding/useOnboardingState"
import { LoadFailed, Loading } from "./shared"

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
        <div className="max-w-3xl pb-8" data-testid="setup-panel">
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
            <ol className="mt-4 divide-y divide-border-base overflow-hidden rounded-xl border border-border-base">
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
                                    "flex w-full items-center gap-4 px-4 py-3 text-left -outline-offset-2 disabled:cursor-default",
                                    !locked && "hover:bg-fill-1",
                                )}
                                data-testid={`setup-step-${key}`}
                            >
                                <StepMarker index={index} done={completed || index < maxStep} current={index === currentStep} />
                                <span className="min-w-0 flex-1">
                                    <span className={cn("block text-sm", locked ? "text-text-3" : "text-text-1")}>{t(`steps.${key}.title`)}</span>
                                    <span className="block text-xs text-text-3">{t(`steps.${key}.desc`)}</span>
                                </span>
                                {!locked && <Outlined.Right className="size-4 shrink-0 text-text-3" />}
                            </button>
                        </li>
                    )
                })}
            </ol>
        </div>
    )
}
