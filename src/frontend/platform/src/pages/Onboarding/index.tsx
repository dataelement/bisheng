import { Button } from "@bisheng/ui";
import { useCallback, useContext, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { Navigate, useNavigate } from "react-router-dom";
import { userContext } from "@/contexts/userContext";
import { startSelfcheckRun } from "@/controllers/API/onboarding";
import { handleUiRequest } from "@/controllers/request";
import { getBrandAssetUrl } from "@/utils/brand";
import { finishGuide, resumeIndex, STEP_KEYS, type StepKey } from "./guideFlow";
import { StepCodeExec } from "./StepCodeExec";
import { StepDefaultModels } from "./StepDefaultModels";
import { StepFileParsing } from "./StepFileParsing";
import { StepModels } from "./StepModels";
import { StepOps } from "./StepOps";
import { StepOptional } from "./StepOptional";
import { StepSecurity } from "./StepSecurity";
import { useOnboardingState } from "./useOnboardingState";

const LAST = STEP_KEYS.length - 1;

/** Full-screen setup guide for the global super admin (F001 AC-01, AC-05..AC-15, AC-40). */
export function Onboarding() {
    const { user } = useContext(userContext);
    if (!user?.is_global_super) return <Navigate to="/403" replace />;
    return <Guide />;
}

function Guide() {
    const { t } = useTranslation("onboarding");
    const navigate = useNavigate();
    const { state, loading, save } = useOnboardingState();
    const [step, setStep] = useState<number | null>(null);
    const [maxStep, setMaxStep] = useState(0);
    const [modelsReady, setModelsReady] = useState(false);
    const [busy, setBusy] = useState(false);
    // Re-entry after completion: every step is open and finishing starts no check (AC-40).
    const completed = state?.status === "completed";

    useEffect(() => {
        if (!state || step !== null) return;
        const index = resumeIndex(state);
        setStep(index);
        setMaxStep(completed ? LAST : index);
    }, [state, step, completed]);

    const handleModelsReady = useCallback((ready: boolean) => setModelsReady(ready), []);

    if (loading || step === null || !state) return <p className="p-10 text-text-3">{t("loading")}</p>;

    const key = STEP_KEYS[step];
    const status = state.status;
    const blocked = key === "models" && !modelsReady;

    const goTo = handleUiRequest(async (index: number) => {
        setStep(index);
        setMaxStep((value) => Math.max(value, index));
        window.scrollTo(0, 0);
        // Progress is saved on every move so closing the browser resumes here (AC-07).
        await save({ status, current_step: STEP_KEYS[index] });
    });

    const handleSkip = handleUiRequest(async () => {
        await save({ status: "skipped", current_step: key });
        // Full reload: the landing logic re-reads the state and no longer redirects here (AC-05).
        window.location.href = `${__APP_ENV__.BASE_URL}/admin`;
    });

    const handleFinish = handleUiRequest(async () => {
        if (completed) {
            navigate("/admin");
            return;
        }
        setBusy(true);
        try {
            const runId = await finishGuide({ save, start: startSelfcheckRun });
            navigate(runId ? `/system-check?run=${runId}` : "/system-check");
        } finally {
            setBusy(false);
        }
    });

    const hint = blocked ? t("foot.modelsBlocked") : "";
    const content: Record<StepKey, JSX.Element> = {
        ops: <StepOps />,
        models: <StepModels onReadyChange={handleModelsReady} />,
        default_models: <StepDefaultModels />,
        file_parsing: <StepFileParsing />,
        code_exec: <StepCodeExec />,
        security: <StepSecurity />,
        optional: <StepOptional onGoTo={(target) => goTo(STEP_KEYS.indexOf(target))} />,
    };

    return (
        <div className="min-h-screen bg-fill-1 text-text-1" data-testid="onboarding-page">
            <header className="sticky top-0 z-10 flex h-14 items-center gap-3 border-b border-border-base bg-bg-page px-6">
                <img src={getBrandAssetUrl("headerLogoLight", "/assets/bisheng/login-logo-small.png")} className="w-[104px] dark:hidden" alt="" />
                <img src={getBrandAssetUrl("headerLogoDark", "/assets/bisheng/logo-small-dark.png")} className="hidden w-[104px] dark:block" alt="" />
                <span className="border-l border-border-base pl-3 text-text-2">{t("title")}</span>
                <span className="flex-1" />
                <Button variant="text" color="default" onClick={completed ? () => navigate("/admin") : handleSkip} data-testid="onboarding-skip">
                    {completed ? t("backToAdmin") : t("skip")}
                </Button>
            </header>
            <div className="grid min-h-[calc(100vh-56px)] grid-cols-[248px_minmax(0,1fr)]">
                <aside className="border-r border-border-base bg-bg-page px-6 py-7" aria-label={t("railLabel")}>
                    <div className="text-xs text-text-3">
                        {completed ? t("rail.reEntry") : t("rail.progress", { current: step + 1, total: STEP_KEYS.length })}
                    </div>
                    <div className="mb-1 mt-2 h-1 overflow-hidden rounded-sm bg-fill-2" aria-hidden>
                        <i className="block h-full bg-blue-main transition-[width] duration-300" style={{ width: `${completed ? 100 : Math.round((step / LAST) * 100)}%` }} />
                    </div>
                    <ol className="mt-5">
                        {STEP_KEYS.map((stepKey, index) => {
                            const done = completed || index < maxStep;
                            const current = index === step;
                            return (
                                <li key={stepKey} className="relative pb-[18px] pl-[34px] last:pb-0">
                                    {index < LAST && (
                                        <span aria-hidden className={`absolute bottom-0.5 left-[9px] top-[22px] w-0.5 ${done ? "bg-blue-main" : "bg-border-base"}`} />
                                    )}
                                    <button
                                        type="button"
                                        className="block text-left disabled:cursor-default"
                                        disabled={index > maxStep}
                                        aria-current={current ? "step" : undefined}
                                        onClick={() => goTo(index)}
                                        data-testid={`onboarding-rail-${stepKey}`}
                                    >
                                        <span
                                            aria-hidden
                                            className={`absolute left-0 top-px grid size-5 place-items-center rounded-full border-2 text-[11px] leading-4 ${
                                                done && !current
                                                    ? "border-blue-main bg-blue-main text-white"
                                                    : current
                                                      ? "border-blue-main bg-bg-page text-blue-main ring-4 ring-blue-50"
                                                      : "border-border-deep bg-bg-page text-text-3"
                                            }`}
                                        >
                                            {done && !current ? "✓" : index + 1}
                                        </span>
                                        <span className={current ? "font-medium text-text-1" : "text-text-2"}>{t(`steps.${stepKey}.title`)}</span>
                                        {current && <span className="mt-0.5 block text-xs text-text-3">{t(`steps.${stepKey}.desc`)}</span>}
                                    </button>
                                </li>
                            );
                        })}
                    </ol>
                </aside>
                <main className="bg-fill-1 px-12 pb-32 pt-10">
                    <div className="max-w-[680px]" key={key}>
                        <h1 className="text-2xl font-medium">{t(`steps.${key}.heading`)}</h1>
                        <p className="mb-6 mt-2 max-w-[60ch] text-text-2">{t(`steps.${key}.lead`)}</p>
                        {content[key]}
                    </div>
                </main>
            </div>
            <footer className="fixed bottom-0 left-[248px] right-0 z-10 h-16 border-t border-border-base bg-bg-page px-12">
                <div className="flex h-full max-w-[680px] items-center gap-3">
                    {step > 0 && (
                        <Button variant="outlined" color="default" onClick={() => goTo(step - 1)} data-testid="onboarding-prev">
                            {t("prev")}
                        </Button>
                    )}
                    <span className="flex-1" />
                    {hint && <span className="text-xs text-text-3">{hint}</span>}
                    {step === LAST ? (
                        <Button loading={busy} onClick={handleFinish} data-testid="onboarding-finish">
                            {completed ? t("done") : t("finish")}
                        </Button>
                    ) : (
                        <Button disabled={blocked} onClick={() => goTo(step + 1)} data-testid="onboarding-next">
                            {t("next")}
                        </Button>
                    )}
                </div>
            </footer>
        </div>
    );
}
