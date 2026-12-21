import { Button, Input } from "@bisheng/ui"
import { Label } from "@/components/bs-ui/label"
import { useTranslation } from "react-i18next"

export interface SandboxProbeResult {
  url: string
  status: string
}

interface SandboxEndpointFieldsProps {
  addressText: string
  token: string
  addressSource: string
  tokenSource: string
  deploymentAddress: string
  testing: boolean
  tested: boolean
  error: string
  results: SandboxProbeResult[]
  onAddressChange: (value: string) => void
  onTokenChange: (value: string) => void
  onTest: () => void
}

const SOURCE_KEYS: Record<string, string> = {
  page: "sandboxSourcePage",
  deployment: "sandboxSourceDeployment",
  default: "sandboxSourceDefault",
}

const STATUS_KEYS: Record<string, string> = {
  ok: "sandboxTestOk",
  unreachable: "sandboxTestUnreachable",
  token_rejected: "sandboxTestTokenRejected",
  busy: "sandboxTestBusy",
}

export function SandboxEndpointFields({
  addressText,
  token,
  addressSource,
  tokenSource,
  deploymentAddress,
  testing,
  tested,
  error,
  results,
  onAddressChange,
  onTokenChange,
  onTest,
}: SandboxEndpointFieldsProps) {
  const { t } = useTranslation("tool")
  const sourceLabel = (source: string) => t(SOURCE_KEYS[source] || "sandboxSourceDefault")
  return (
    <div className="space-y-4">
      <div>
        <Label className="mb-2 block font-semibold" htmlFor="sandbox-address">
          {t("sandboxAddressLabel")} ({sourceLabel(addressSource)})
        </Label>
        <textarea
          id="sandbox-address"
          className="border-input bg-background min-h-[84px] w-full rounded-md border px-3 py-2 text-sm"
          value={addressText}
          placeholder={t("sandboxAddressPlaceholder")}
          onChange={(event) => onAddressChange(event.target.value)}
        />
        <p className="text-muted-foreground mt-2 text-xs">{t("sandboxAddressHint")}</p>
        {deploymentAddress ? (
          <p className="text-muted-foreground mt-1 text-xs">
            {t("sandboxDeploymentAddress")}: {deploymentAddress}
          </p>
        ) : null}
      </div>
      <div>
        <Label className="mb-2 block font-semibold" htmlFor="sandbox-token">
          {t("sandboxTokenLabel")} ({sourceLabel(tokenSource)})
        </Label>
        <div className="flex flex-wrap items-center gap-3">
          <Input
            id="sandbox-token"
            className="min-w-32 flex-1"
            type="password"
            autoComplete="off"
            value={token}
            placeholder={t("sandboxTokenPlaceholder")}
            onChange={(event) => onTokenChange(event.target.value)}
          />
          <Button type="button" variant="outlined" color="default" disabled={testing} onClick={onTest} data-testid="sandbox-test-connection">
            {testing ? t("sandboxTestRunning") : t("sandboxTestConnection")}
          </Button>
        </div>
        {error ? (
          <p role="alert" className="mt-2 text-sm text-destructive" data-testid="sandbox-test-error">
            {error}
          </p>
        ) : null}
        {!testing && !error && tested && results.length === 0 ? (
          <p role="status" className="mt-2 text-sm" data-testid="sandbox-test-empty">
            {t("sandboxTestEmpty")}
          </p>
        ) : null}
        {results.length > 0 ? (
          <div className="mt-2">
            <p className="text-sm font-medium">{t("sandboxTestResult")}</p>
            <ul className="mt-1 space-y-1 text-sm" data-testid="sandbox-test-results">
              {results.map((item) => (
                <li key={item.url} className={item.status === "ok" ? undefined : "text-destructive"}>
                  {item.url} — {t(STATUS_KEYS[item.status] || "sandboxTestUnreachable")}
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {tested && <p className="text-muted-foreground mt-2 text-xs">{t("sandboxTestScope")}</p>}
      </div>
    </div>
  )
}
