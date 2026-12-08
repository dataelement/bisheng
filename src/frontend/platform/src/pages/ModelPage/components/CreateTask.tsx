import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { isApiError } from '@bisheng/api-client';
import { Button } from '@bisheng/ui';
import { Input } from '@bisheng/ui';
import { Label } from '@/components/bs-ui/label';
import { Select } from '@bisheng/ui';
import { useSelectLabels } from '@/components/bs-comp/formFields/useSelectLabels';
import { RadioGroup, Radio as RadioGroupItem } from '@bisheng/ui';
import { showApiError } from '@/controllers/request';
import { DatasetCredentials, discoverTrainingModels, listTrainingServices, preflightTraining, submitTraining,
    TrainingCapability, TrainingDataType, TrainingFile, TrainingMethod, TrainingRequest, TrainingServiceOption } from '@/controllers/API/finetuneV2';
import { CreateTaskList } from './CreateTaskList';
import { safeDatasetImportError } from './DatasetImportDialog';
import { DatasetSourceCredentials } from './DatasetSourceCredentials';
import { compatibleTrainingFiles, methodTrainingParameters, selectableTrainingModels, trainingFailureReason, validTrainingParameters } from './finetuneHelpers';
import { TrainingMethodField } from './TrainingMethodField';

interface Props { rtClick?: () => void; gpuClick: () => void; onCancel: () => void; onCreate: (id: string) => void; servicesVersion?: number }
type ServiceStatus = 'checking' | 'available' | 'unavailable' | 'outdated' | 'noUsableModels';
type CheckedService = TrainingServiceOption & { status: ServiceStatus; models: TrainingCapability[] };
const serviceStatusLabels = { checking: 'finetune.serviceChecking', unavailable: 'finetune.serviceUnavailable',
    outdated: 'finetune.serviceOutdated', noUsableModels: 'finetune.serviceNoUsableModels' };
const initialParameters = { max_steps: 8, learning_rate: 0.0001, lora_rank: 8, freeze_trainable_layers: 2, cutoff_len: 1024,
    per_device_train_batch_size: 1, gradient_accumulation_steps: 1, num_train_epochs: 1 };
const dataTypes: TrainingDataType[] = ['text', 'image_text', 'video_text'];
const modelNamePattern = /^[a-zA-Z][a-zA-Z\d_.-]{0,49}$/;
// Full fine-tuning moves every weight, so it starts from a smaller learning rate than LoRA or freeze.
const defaultLearningRate: Record<TrainingMethod, number> = { lora: 0.0001, freeze: 0.0001, full: 0.00001 };
export function CreateTask({ rtClick, gpuClick, onCancel, onCreate, servicesVersion }: Props) {
    const { t } = useTranslation('model');
    const selectLabels = useSelectLabels();
    const [services, setServices] = useState<CheckedService[]>([]);
    const [serviceId, setServiceId] = useState('');
    const [capabilityId, setCapabilityId] = useState('');
    const [dataType, setDataType] = useState<TrainingDataType>('text');
    const [files, setFiles] = useState<TrainingFile[]>([]);
    const [credentials, setCredentials] = useState<DatasetCredentials>({});
    const [modelName, setModelName] = useState('');
    const [modelNameValidationRequested, setModelNameValidationRequested] = useState(false);
    const modelNameInput = useRef<HTMLInputElement>(null);
    const modelNameInvalid = modelNameValidationRequested && !modelNamePattern.test(modelName);
    const [method, setMethod] = useState<TrainingMethod>('lora');
    const [maxStepsInput, setMaxStepsInput] = useState('8');
    const [parameters, setParameters] = useState<Record<string, number>>(initialParameters);
    const [error, setError] = useState('');
    const [busy, setBusy] = useState(false);
    const [datasetBusy, setDatasetBusy] = useState(false);
    useEffect(() => {
        let active = true;
        setServices([]); setServiceId(''); setCapabilityId('');
        void listTrainingServices().then(async rows => {
            if (!active) return;
            const validRows = rows.filter(row => row.id != null && String(row.id) !== '');
            setServices(validRows.map(row => ({ ...row, status: 'checking', models: [] })));
            await Promise.all(validRows.map(async row => {
                let status: ServiceStatus;
                let models: TrainingCapability[] = [];
                try {
                    models = (await discoverTrainingModels(row.id, { showError: false, timeout: 10000 })).models;
                    const compatibleCounts = dataTypes.map(type => selectableTrainingModels(models, type).length);
                    status = compatibleCounts.some(Boolean) ? 'available' : 'noUsableModels';
                } catch (failure) {
                    models = [];
                    status = isApiError(failure) && failure.status_code === 10133 ? 'outdated' : 'unavailable';
                }
                if (active) setServices(current => current.map(service => service.id === row.id ? { ...service, status, models } : service));
            }));
        }).catch(showApiError);
        return () => { active = false; };
    }, [servicesVersion]);
    const selectedService = services.find(service => String(service.id) === serviceId);
    const capabilities = selectedService?.status === 'available' ? selectedService.models : [];
    const handleServiceChange = (value: string) => {
        if (!services.some(service => String(service.id) === value && service.status === 'available')) return;
        setServiceId(value); setCapabilityId(''); setError('');
    };
    const remote = files[0]?.dataset_report.delivery === 'remote' ? files[0].dataset_report.remote : undefined;
    const handleFilesChange = (next: TrainingFile[]) => { setFiles(next); setCredentials({}); };
    const models = selectableTrainingModels(capabilities, dataType);
    const selected = models.find(item => item.capability_id === capabilityId);
    const supportedMethods = selected?.training_methods ?? ['lora', 'freeze', 'full'];
    // A model switch must not silently keep a method the new model does not offer.
    const activeMethod: TrainingMethod = supportedMethods.includes(method) ? method : 'lora';
    const handleMethodChange = (next: TrainingMethod) => {
        setParameters(old => old.learning_rate === defaultLearningRate[method] ? { ...old, learning_rate: defaultLearningRate[next] } : old);
        setMethod(next);
    };
    const handleModelChange = (value: string) => {
        setCapabilityId(value);
        const next = models.find(model => model.capability_id === value);
        if (next && !next.training_methods.includes(method)) {
            const nextMethod = next.training_methods.find((item): item is TrainingMethod => item === 'lora' || item === 'freeze' || item === 'full');
            if (nextMethod) handleMethodChange(nextMethod);
        }
    };
    const visibleParameters = methodTrainingParameters(parameters, activeMethod);
    const handleTypeChange = (value: TrainingDataType) => {
        setDataType(value); setCapabilityId(''); handleFilesChange([]); setError(''); handleMethodChange('lora');
    };
    const handleCreate = async () => {
        setError('');
        if (!selected?.base_model_id || !serviceId) { setError(t('finetune.selectValidatedCapability')); return; }
        if (!modelNamePattern.test(modelName)) {
            setModelNameValidationRequested(true);
            modelNameInput.current?.focus();
            return;
        }
        if (files.length !== 1 || compatibleTrainingFiles(files, dataType).length !== files.length) { setError(t('finetune.selectCheckedDataset')); return; }
        if (!validTrainingParameters(visibleParameters)) { setError(t('finetune.invalidParameters')); return; }
        if (remote?.type === 'sftp' && !credentials.password) { setError(t('finetune.datasetSourcePasswordRequired')); return; }
        const request: TrainingRequest = { contract_version: 2, server: Number(serviceId), base_model: selected.base_model_id,
            capability_id: selected.capability_id, data_type: dataType, method: activeMethod, model_name: modelName,
            extra_params: visibleParameters, train_data: files, preset_data: [], dataset_report: { files: files.map(file => file.dataset_report) },
            ...(remote ? { dataset_credentials: credentials } : {}) };
        setBusy(true);
        try {
            const result = await preflightTraining(request);
            if (!result.passed) { setError(`${t('finetune.preflightFailed')}: ${result.checks.filter(check => !check.passed).map(check => `${check.name}: ${JSON.stringify(check.detail ?? '')}`).join('; ')}`); return; }
            const task = await submitTraining(request);
            setCredentials({});
            onCreate(task.id);
        } catch (failure) {
            // A rejected data source means no task was created, so the "check the task list" advice does not apply.
            // The error-code copy already says the task was not created; only the located reason is appended.
            const sourceError = isApiError(failure) && failure.status_code === 10132
                ? safeDatasetImportError(failure, credentials, '', t('finetune.datasetErrorDetail')).trim() || t('finetune.datasetSourceCheckFailed') : '';
            setError(sourceError || trainingFailureReason(failure) || t('finetune.submitFailed'));
            showApiError(failure);
        } finally { setBusy(false); }
    };
    return <div className="pt-2 px-2 pb-10 space-y-6 overflow-y-auto h-[calc(100vh-162px-var(--license-banner-h,0px))]">
        <div className="border-b pb-2 flex justify-between items-center"><h1>{t('finetune.createTrainingTask')}</h1>{rtClick && <Button variant="outlined" onClick={rtClick}>{t('finetune.rtServiceManagement')}</Button>}</div>
        <fieldset disabled={busy} className="space-y-6">
            <div className="space-y-2"><Label>{t('finetune.dataType')}</Label><RadioGroup value={dataType} className="flex gap-6" onValueChange={handleTypeChange}>
                {dataTypes.map(type => <div key={type} className="flex items-center gap-2"><RadioGroupItem id={`training-${type}`} value={type} /><Label htmlFor={`training-${type}`}>{t(`finetune.type_${type}`)}</Label></div>)}
            </RadioGroup></div>
            <div className="space-y-2"><Label>{t('finetune.rtService')}</Label><div className="flex gap-3">
                <Select {...selectLabels} value={serviceId || null} onChange={value => handleServiceChange(value == null ? "" : String(value))} className="max-w-[400px]" aria-label={t("finetune.rtService")} placeholder={t("finetune.selectRTService")} options={services.map(service => ({value: String(service.id), label: service.server, disabled: service.status !== 'available', description: service.status === 'available' ? undefined : t(serviceStatusLabels[service.status])}))} />
                <Button variant="outlined" onClick={gpuClick}>{t('finetune.gpuResourceUsage')}</Button>
            </div></div>
            <div className="space-y-2"><Label>{t('finetune.baseModel')}</Label>
                <Select {...selectLabels} value={capabilityId || null} onChange={value => handleModelChange(value == null ? "" : String(value))} disabled={!models.length} className="max-w-[500px]" aria-label={t("finetune.baseModel")} placeholder={t("finetune.selectBaseModel")} options={models.map(model => ({value: model.capability_id, label: model.model_name}))} />
                <p className="text-sm text-muted-foreground">{t(models.length ? 'finetune.modelSourceHint' : 'finetune.noCompatibleModels')}</p>
            </div>
            <div className="space-y-2">
                <Label htmlFor="training-name">{t('finetune.finetuneModelName')}</Label>
                <Input ref={modelNameInput} id="training-name" value={modelName} onChange={event => setModelName(event.target.value)} placeholder="support-model-v1" className="max-w-[500px]" status={modelNameInvalid ? 'error' : undefined} aria-describedby="training-name-hint" aria-errormessage={modelNameInvalid ? 'training-name-hint' : undefined} />
                <p id="training-name-hint" role={modelNameInvalid ? 'alert' : undefined} className={modelNameInvalid ? 'text-sm text-danger' : 'text-sm text-muted-foreground'}>{t('finetune.modelNameHint')}</p>
            </div>
            <div className="space-y-2 border-t pt-4"><Label>{t('finetune.dataset')}</Label><CreateTaskList key={dataType} dataType={dataType} files={files} onChange={handleFilesChange} onBusyChange={setDatasetBusy} />
                {remote && <DatasetSourceCredentials location={remote} value={credentials} onChange={setCredentials} />}</div>
            <div className="space-y-3 border-t pt-4"><TrainingMethodField value={activeMethod} supported={supportedMethods} onChange={handleMethodChange} /><p className="text-sm text-muted-foreground">{t('finetune.smallRunHint')}</p>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">{Object.entries(visibleParameters).map(([name, value]) => <div key={name} className="space-y-1"><Label htmlFor={`param-${name}`}>{t(`finetune.param_${name}`)}</Label><Input id={`param-${name}`} type={name === 'max_steps' ? 'text' : 'number'} inputMode={name === 'max_steps' ? 'numeric' : undefined} step={name === 'learning_rate' ? '0.00001' : name === 'num_train_epochs' ? '0.1' : '1'} min={name === 'max_steps' ? -1 : 0} value={name === 'max_steps' ? maxStepsInput : value} onChange={event => { if (name === 'max_steps') setMaxStepsInput(event.target.value); const parsed = event.target.value.trim() === '' ? NaN : Number(event.target.value); setParameters(old => ({ ...old, [name]: parsed })); }} /></div>)}</div>
            </div>
        </fieldset>
        {busy && <p role="status" className="text-sm text-muted-foreground">{t('finetune.submitTransferHint')}</p>}
        {error && <p role="alert" className="text-sm text-red-500">{error}</p>}
        <div className="flex gap-3"><Button disabled={busy || datasetBusy} onClick={() => void handleCreate()}>{t(busy ? 'finetune.checkingAndSubmitting' : 'finetune.checkAndCreate')}</Button><Button disabled={busy || datasetBusy} variant="outlined" onClick={onCancel}>{t('bs:cancel')}</Button></div>
    </div>;
}
