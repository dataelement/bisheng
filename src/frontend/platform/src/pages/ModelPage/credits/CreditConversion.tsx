import { LoadingState } from "@/components/bs-icons/loading/LoadingState";
import type { CreditSettings, PricingCurrency } from "@/controllers/API/modelPricing";
import { isValidPrice, priceMicro } from "@/pages/ModelPage/manage/modelPricing";
import { creditPricingErrorKey, useCreditSettings } from "@/pages/ModelPage/manage/dsh/useCreditPricing";
import { Alert, Button, Input, Modal, Segmented, toast } from "@bisheng/ui";
import { useId, useState } from "react";
import { useTranslation } from "react-i18next";

// Same bounds as the server (micro-units): one credit 0.0001-100, USD/CNY rate 0.01-100.
const CREDIT_VALUE_RANGE = [100, 100_000_000] as const;
const RATE_RANGE = [10_000, 100_000_000] as const;
const inRange = (value: string, [low, high]: readonly [number, number]) =>
    isValidPrice(value) && priceMicro(value) >= low && priceMicro(value) <= high;

/** F030: the conversion rarely changes, so the page shows one line and edits it in a dialog. */
export function CreditConversion() {
    const { t } = useTranslation();
    const { settings } = useCreditSettings();
    const [editing, setEditing] = useState(false);
    const saved = settings.data;
    const currencyName = (value: PricingCurrency) => t(value === "USD" ? "dsh.pricing.currencyUSD" : "dsh.pricing.currencyCNY");

    if (!saved) {
        return <p role={settings.isError ? "alert" : "status"} className="flex items-center gap-2 text-sm">
            {settings.isError ? t("dsh.pricing.unavailable") : <LoadingState label={t("dsh.loading")} />}
            {settings.isError && <Button variant="link" size="small" className="h-auto px-0"
                onClick={() => void settings.refetch()}>{t("dsh.pricing.refresh")}</Button>}
        </p>;
    }
    return <section aria-label={t("dsh.pricing.settings")} className="flex flex-wrap items-center gap-x-6 gap-y-2 text-sm">
        <span className="font-medium">{t("dsh.pricing.creditValueHelp", { value: saved.credit_value, currency: currencyName(saved.currency) })}</span>
        <span className="text-muted-foreground">{t("dsh.creditsPage.rateSummary", { rate: saved.usd_cny_rate })}</span>
        <Button variant="link" size="small" className="h-auto px-0" onClick={() => setEditing(true)}>{t("dsh.creditsPage.editConversion")}</Button>
        {editing && <ConversionDialog saved={saved} currencyName={currencyName} onClose={() => setEditing(false)} />}
    </section>;
}

function ConversionDialog({ saved, currencyName, onClose }: {
    saved: CreditSettings
    currencyName: (value: PricingCurrency) => string
    onClose: () => void
}) {
    const { t } = useTranslation();
    const fieldId = useId();
    const { mutation } = useCreditSettings();
    const [currency, setCurrency] = useState<PricingCurrency>(saved.currency);
    const [creditValue, setCreditValue] = useState(saved.credit_value);
    const [rate, setRate] = useState(saved.usd_cny_rate);
    const [error, setError] = useState<string | null>(null);
    const creditValid = inRange(creditValue, CREDIT_VALUE_RANGE);
    const rateValid = inRange(rate, RATE_RANGE);
    const dirty = currency !== saved.currency || creditValue !== saved.credit_value || rate !== saved.usd_cny_rate;
    const pending = mutation.isLoading;
    const usdCny = rateValid ? rate : saved.usd_cny_rate;
    // Switching the currency keeps the credit value's number, so each credit is worth a different amount.
    const times = currency === "USD" ? usdCny : String(Number((1 / Number(usdCny)).toFixed(4)));

    const save = () => {
        if (!dirty || !creditValid || !rateValid || pending) return;
        setError(null);
        mutation.mutate(
            { ...saved, currency, credit_value: creditValue, usd_cny_rate: rate },
            {
                onSuccess: () => {
                    toast.show({ type: "success", message: t("dsh.creditsPage.conversionSaved") });
                    onClose();
                },
                onError: reason => setError(creditPricingErrorKey(reason)),
            },
        );
    };

    return <Modal open onOpenChange={open => { if (!open) onClose(); }} size="medium"
        title={t("dsh.creditsPage.conversionTitle")} description={t("dsh.pricing.settingsHelp")}
        closeLabel={t("dsh.unified.cancel")} submitting={pending}
        footer={<>
            <Button variant="outlined" color="default" disabled={pending} onClick={onClose}>{t("dsh.pricing.cancel")}</Button>
            <Button loading={pending} disabled={!dirty || !creditValid || !rateValid} onClick={save}>
                {t(pending ? "dsh.pricing.saving" : "dsh.pricing.save")}
            </Button>
        </>}>
        <div className="space-y-4 py-1">
            <div className="space-y-1.5">
                <label htmlFor={`${fieldId}-credit`} className="text-sm">{t("dsh.pricing.creditValue")}</label>
                <div className="flex items-center gap-2">
                    <Input id={`${fieldId}-credit`} className="w-48" inputMode="decimal" value={creditValue} disabled={pending}
                        status={creditValid ? undefined : "error"} aria-describedby={`${fieldId}-credit-help`}
                        onChange={event => { setCreditValue(event.target.value.trim()); setError(null); }} />
                    <Segmented aria-label={t("dsh.pricing.currency")} value={currency} disabled={pending}
                        onChange={value => { setCurrency(value as PricingCurrency); setError(null); }}
                        options={[
                            { value: "CNY", label: currencyName("CNY") },
                            { value: "USD", label: currencyName("USD") },
                        ]} />
                </div>
                <p id={`${fieldId}-credit-help`} role={creditValid ? undefined : "alert"}
                    className={`text-xs ${creditValid ? "text-muted-foreground" : "text-destructive"}`}>
                    {creditValid
                        ? t("dsh.pricing.creditValueHelp", { value: creditValue, currency: currencyName(currency) })
                        : t("dsh.pricing.creditValueInvalid")}
                </p>
            </div>
            {currency !== saved.currency && <Alert type="warning" description={t("dsh.creditsPage.switchCurrencyNotice", {
                value: creditValue, from: currencyName(saved.currency), to: currencyName(currency), rate: usdCny, times,
            })} />}
            <div className="space-y-1.5">
                <label htmlFor={`${fieldId}-rate`} className="text-sm">{t("dsh.pricing.rate")}</label>
                <Input id={`${fieldId}-rate`} className="w-48" inputMode="decimal" value={rate} disabled={pending}
                    status={rateValid ? undefined : "error"} aria-describedby={`${fieldId}-rate-help`}
                    onChange={event => { setRate(event.target.value.trim()); setError(null); }} />
                <p id={`${fieldId}-rate-help`} role={rateValid ? undefined : "alert"}
                    className={`text-xs ${rateValid ? "text-muted-foreground" : "text-destructive"}`}>
                    {t(rateValid ? "dsh.pricing.rateHelp" : "dsh.pricing.rateInvalid")}
                </p>
            </div>
            {error && <p role="alert" className="text-sm text-destructive">{t(error)}</p>}
        </div>
    </Modal>;
}
