// @ts-strict-ignore
import { Button, Input } from '@bisheng/ui';

import { DialogClose, DialogFooter } from "@/components/bs-ui/dialog";
import { PassInput } from '@/components/bs-comp/formFields/PassInput';
import { Label } from "@/components/bs-ui/label";
import { RadioGroup, Radio as RadioGroupItem } from "@bisheng/ui";
import { getSandboxConfApi, saveSandboxConfApi, testSandboxConfApi } from "@/controllers/API/tools";
import { userContext } from "@/contexts/userContext";
import { useContext, useEffect, useRef, useState } from 'react';
import { useTranslation } from "react-i18next";
import { AppHint } from "../../components/AppHint";
import { InputField } from "./InputField";
import { SandboxEndpointFields, type SandboxProbeResult } from "./SandboxEndpointFields";
import { parseSandboxEndpoints, sandboxSavePlan } from "./sandboxEndpoint";

const CodeExecutorForm = ({ formData, onSubmit }) => {
    const { t } = useTranslation('tool');
    const { user } = useContext(userContext);
    // Sandbox endpoints/token are deployment-wide (see F086 AC-02): only the
    // platform super admin may read or write them. Everyone else can still pick
    // the execution mode, so never issue the global-config request for them.
    const canConfigSandbox = Boolean(user?.is_global_super);
    const domainRef = useRef(null);
    const apiKeyRef = useRef(null);

    const [localFormData, setLocalFormData] = useState(() => {
        // Extract all configurations from form data
        const executionMode = formData.type || 'local';
        const serviceProvider = formData.config?.e2b?.type || 'private';

        // Get both configurations at the same time
        const privateDomain = formData.config?.private?.domain || formData.config?.e2b_private?.domain || '';
        const privateApiKey = formData.config?.private?.api_key || formData.config?.e2b_private?.api_key || '';
        const officialApiKey = formData.config?.official?.api_key || formData.config?.e2b_official?.api_key || '';
        const lumicageApiKey = formData.config?.lumicage?.api_key || '';
        const lumicageDomain = formData.config?.lumicage?.domain || '';

        return {
            executionMode,
            maxRuntime: String(formData.max_runtime_s ?? 1800),
            serviceProvider,
            privateDomain,
            privateApiKey,
            officialApiKey,
            lumicageApiKey,
            lumicageDomain
        };
    });

    const [errors, setErrors] = useState({});
    const [saving, setSaving] = useState(false);
    const [testing, setTesting] = useState(false);
    const [probeTested, setProbeTested] = useState(false);
    const [probeError, setProbeError] = useState('');
    const [probeResults, setProbeResults] = useState<SandboxProbeResult[]>([]);
    const loadedSandbox = useRef({ addressText: '', token: '' });
    const [sandbox, setSandbox] = useState({
        addressText: '',
        token: '',
        addressSource: 'default',
        tokenSource: 'default',
        deploymentAddress: '',
    });

    useEffect(() => {
        if (!canConfigSandbox) return;
        let cancelled = false;
        getSandboxConfApi()
            .then((data) => {
                if (cancelled || !data) return;
                const addressText = Array.isArray(data.endpoints) ? data.endpoints.join('\n') : '';
                const token = data.token || '';
                loadedSandbox.current = { addressText, token };
                setSandbox({
                    addressText,
                    token,
                    addressSource: data.address_source || 'default',
                    tokenSource: data.token_source || 'default',
                    deploymentAddress: data.deployment_address || '',
                });
            })
            .catch(() => undefined);
        return () => {
            cancelled = true;
        };
    }, [canConfigSandbox]);

    useEffect(() => {
        if (domainRef.current) {
            domainRef.current.value = '';
        }
        if (apiKeyRef.current) {
            apiKeyRef.current.value = '';
        }
    }, []);

    const handleChange = (e) => {
        const { name, value } = e.target;
        setLocalFormData((prev) => ({ ...prev, [name]: value }));
    };

    const handleExecutionModeChange = (value) => {
        setLocalFormData((prev) => ({ ...prev, executionMode: value }));
    };

    const handleServiceProviderChange = (value) => {
        setLocalFormData((prev) => ({ ...prev, serviceProvider: value }));
    };

    const validateForm = () => {
        const formErrors = {};
        let isValid = true;
        const maxRuntime = Number(localFormData.maxRuntime);
        if (!Number.isInteger(maxRuntime) || maxRuntime < 10 || maxRuntime > 3600) {
            formErrors.maxRuntime = t('codeExecutionTimeLimitInvalid');
            isValid = false;
        }

        if (localFormData.executionMode === 'e2b') {
            // Validate configuration of the currently selected service provider
            if (localFormData.serviceProvider === 'private') {
                if (!localFormData.privateDomain) {
                    formErrors.privateDomain = t('domainCannotBeEmpty');
                    isValid = false;
                }
                if (!localFormData.privateApiKey) {
                    formErrors.privateApiKey = t('apiKeyCannotBeEmpty');
                    isValid = false;
                }
            } else {
                if (!localFormData.officialApiKey) {
                    formErrors.officialApiKey = t('apiKeyCannotBeEmpty');
                    isValid = false;
                }
            }
        }
        if (localFormData.executionMode === 'lumicage') {
            if (!localFormData.lumicageApiKey) {
                formErrors.lumicageApiKey = t('apiKeyCannotBeEmpty');
                isValid = false;
            }
        }
        setErrors(formErrors);
        return isValid;
    };

    const clearProbe = () => {
        setProbeTested(false);
        setProbeError('');
        setProbeResults([]);
    };

    const handleTestConnection = async () => {
        setTesting(true);
        setProbeTested(false);
        setProbeError('');
        setProbeResults([]);
        try {
            const data = await testSandboxConfApi({
                endpoints: parseSandboxEndpoints(sandbox.addressText),
                token: sandbox.token,
            });
            setProbeResults(Array.isArray(data?.results) ? data.results : []);
            setProbeTested(true);
        } catch (error) {
            const message = typeof error === 'string'
                ? error
                : error instanceof Error
                    ? error.message
                    : '';
            setProbeError(message || t('sandboxTestFailed'));
            setProbeResults([]);
        } finally {
            setTesting(false);
        }
    };

    const handleSubmit = async (e) => {
        e.preventDefault();
        if (!validateForm()) return;
        const submitData = {
            type: localFormData.executionMode,
            max_runtime_s: Number(localFormData.maxRuntime),
            config: {
                e2b: {
                    type: localFormData.serviceProvider,
                    ...(localFormData.serviceProvider === 'private' && {
                        domain: localFormData.privateDomain,
                        api_key: localFormData.privateApiKey
                    }),
                    ...(localFormData.serviceProvider === 'official' && {
                        api_key: localFormData.officialApiKey
                    })
                },
                private: {
                    domain: localFormData.privateDomain,
                    api_key: localFormData.privateApiKey
                },
                official: {
                    api_key: localFormData.officialApiKey
                },
                lumicage: {
                    api_key: localFormData.lumicageApiKey,
                    domain: localFormData.lumicageDomain.trim()
                },
                // Pool URL / token stay in system config, never extra.
                container: {}
            }
        };
        const changed = sandbox.addressText !== loadedSandbox.current.addressText
            || sandbox.token !== loadedSandbox.current.token;
        if (canConfigSandbox && sandboxSavePlan(localFormData.executionMode, changed) === 'sandbox-then-tool') {
            setSaving(true);
            try {
                await saveSandboxConfApi({
                    endpoints: parseSandboxEndpoints(sandbox.addressText),
                    token: sandbox.token,
                });
            } catch {
                return;
            } finally {
                setSaving(false);
            }
        }
        onSubmit(submitData);
    };

    return (
        <>
            <div>
                <Label id="code-exec-mode-label" className="mb-3 block font-semibold">
                    {t('executionModeLabel')}
                </Label>
                <RadioGroup
                    aria-labelledby="code-exec-mode-label"
                    value={localFormData.executionMode}
                    className="flex flex-wrap gap-6"
                    onValueChange={handleExecutionModeChange}
                >
                    <div className="flex items-center space-x-2">
                        <RadioGroupItem value="local" id="execution-local" data-testid="code-exec-mode-local" />
                        <Label htmlFor="execution-local">
                            {t('executionLocalLabel')}
                        </Label>
                    </div>
                    <div className="flex items-center space-x-2">
                        <RadioGroupItem value="container" id="execution-container" data-testid="code-exec-mode-container" />
                        <Label htmlFor="execution-container">
                            {t('executionContainerLabel')}{' '}
                            <AppHint content={t('executionContainerHint')} />
                        </Label>
                    </div>
                    <div className="flex items-center space-x-2">
                        <RadioGroupItem value="e2b" id="execution-e2b" data-testid="code-exec-mode-e2b" />
                        <Label htmlFor="execution-e2b">
                            {t('executionE2bLabel')}
                        </Label>
                    </div>
                    <div className="flex items-center space-x-2">
                        <RadioGroupItem value="lumicage" id="execution-lumicage" data-testid="code-exec-mode-lumicage" />
                        <Label htmlFor="execution-lumicage">
                            {t('executionLumicageLabel')}{' '}
                            <AppHint content={t('executionLumicageTooltip')} />
                        </Label>
                    </div>
                </RadioGroup>
            </div>

            <div className="-mx-2 rounded-lg border border-dashed border-primary/50 bg-primary/10 p-3">
                <Label htmlFor="code-exec-max-runtime" className="block font-semibold">
                    {t('codeExecutionTimeLimit')}
                </Label>
                <div className="mt-2 flex flex-wrap items-center gap-3">
                    <Input
                        id="code-exec-max-runtime"
                        name="maxRuntime"
                        type="number"
                        min={10}
                        max={3600}
                        step={1}
                        value={localFormData.maxRuntime}
                        onChange={handleChange}
                        aria-invalid={Boolean(errors.maxRuntime)}
                        aria-describedby={errors.maxRuntime ? 'code-exec-range code-exec-time-hint code-exec-time-error' : 'code-exec-range code-exec-time-hint'}
                        className="w-[200px] max-w-full bg-background"
                        data-testid="code-exec-max-runtime"
                    />
                    <span id="code-exec-range" className="text-sm text-muted-foreground">{t('codeExecutionTimeLimitRange')}</span>
                </div>
                <p id="code-exec-time-hint" className="mt-2 whitespace-pre-line text-xs leading-relaxed text-muted-foreground">
                    {t('codeExecutionTimeLimitHint')}
                </p>
                {errors.maxRuntime && (
                    <p id="code-exec-time-error" role="alert" className="mt-1 text-xs text-destructive">{errors.maxRuntime}</p>
                )}
            </div>

            {localFormData.executionMode === 'container' && (
                canConfigSandbox ? (
                    <SandboxEndpointFields
                        addressText={sandbox.addressText}
                        token={sandbox.token}
                        addressSource={sandbox.addressSource}
                        tokenSource={sandbox.tokenSource}
                        deploymentAddress={sandbox.deploymentAddress}
                        testing={testing}
                        tested={probeTested}
                        error={probeError}
                        results={probeResults}
                        onAddressChange={(value) => {
                            clearProbe();
                            setSandbox((prev) => ({ ...prev, addressText: value }));
                        }}
                        onTokenChange={(value) => {
                            clearProbe();
                            setSandbox((prev) => ({ ...prev, token: value }));
                        }}
                        onTest={handleTestConnection}
                    />
                ) : (
                    <p className="text-muted-foreground text-sm">{t('sandboxAdminOnlyHint')}</p>
                )
            )}

            {/* Show configuration only when E2B sandbox execution is selected */}
            {localFormData.executionMode === 'e2b' && (
                <div className="space-y-4">
                    <div>
                        <Label className="mb-3 block">
                            {t('serviceProviderLabel')}
                        </Label>
                        <RadioGroup
                            value={localFormData.serviceProvider}
                            className="flex gap-6"
                            onValueChange={handleServiceProviderChange}
                        >
                            <div className="flex items-center space-x-2">
                                <RadioGroupItem value="private" id="provider-private" />
                                <Label htmlFor="provider-private">
                                    {t('providerPrivateLabel')}{' '}
                                    <AppHint content={t('providerPrivateTooltip')} />
                                </Label>
                            </div>
                            <div className="flex items-center space-x-2">
                                <RadioGroupItem value="official" id="provider-official" />
                                <Label htmlFor="provider-official">
                                    {t('providerOfficialLabel')}{' '}
                                    <AppHint content={t('providerOfficialTooltip')} />
                                </Label>
                            </div>
                        </RadioGroup>
                    </div>

                    {localFormData.serviceProvider === 'private' && (
                        <InputField
                            required
                            label={<Label>Domain</Label>}
                            id="e2b-domain-input"
                            name="privateDomain"
                            placeholder="https://e2b.internal.mycorp"
                            value={localFormData.privateDomain}
                            onChange={handleChange}
                            error={errors.privateDomain}
                        />
                    )}

                    <PassInput
                        required
                        id="e2b-apikey-input"
                        label={<Label>API Key</Label>}
                        placeholder={t('enterApiKeyPlaceholder')}
                        type='text'
                        name={localFormData.serviceProvider === 'private' ? 'privateApiKey' : 'officialApiKey'}
                        onChange={handleChange}
                        value={localFormData.serviceProvider === 'private' ? localFormData.privateApiKey : localFormData.officialApiKey}
                        error={localFormData.serviceProvider === 'private' ? errors.privateApiKey : errors.officialApiKey}
                    />
                </div>
            )}

            {localFormData.executionMode === 'lumicage' && (
                <div className="space-y-4">
                    <PassInput
                        required
                        id="lumicage-apikey-input"
                        label={<Label>API Key</Label>}
                        placeholder={t('enterApiKeyPlaceholder')}
                        type='text'
                        name="lumicageApiKey"
                        onChange={handleChange}
                        value={localFormData.lumicageApiKey}
                        error={errors.lumicageApiKey}
                    />
                    <InputField
                        label={
                            <Label>
                                Domain{' '}
                                <AppHint content={t('lumicageDomainTooltip')} />
                            </Label>
                        }
                        id="lumicage-domain-input"
                        name="lumicageDomain"
                        placeholder="lumicage.dev"
                        value={localFormData.lumicageDomain}
                        onChange={handleChange}
                        error={errors.lumicageDomain}
                    />
                </div>
            )}

            <DialogFooter className="-mx-7 -mb-5 mt-1 border-t px-7 py-3">
                <DialogClose asChild>
                    <Button variant="outlined" type="button" color="default">
                        {t('cancel', { ns: 'bs' })}
                    </Button>
                </DialogClose>
                <Button disabled={saving} onClick={handleSubmit} data-testid="code-exec-save">
                    {t('save', { ns: 'bs' })}
                </Button>
            </DialogFooter>
        </>
    );
};

export default CodeExecutorForm;
