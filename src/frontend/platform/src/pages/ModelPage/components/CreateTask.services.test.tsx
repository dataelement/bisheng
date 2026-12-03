import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import { ApiError } from '@bisheng/api-client';
import { CreateTask } from './CreateTask';
import { discoverTrainingModels, listTrainingServices, preflightTraining, submitTraining, type TrainingCapability } from '@/controllers/API/finetuneV2';
import { getTrainingDatasetPreview, listTrainingDatasets } from '@/controllers/API/finetuneDatasets';
import { showApiError } from '@/controllers/request';

vi.mock('@/controllers/API/finetuneV2', () => ({ listTrainingServices: vi.fn(), discoverTrainingModels: vi.fn(), preflightTraining: vi.fn(), submitTraining: vi.fn() }));
vi.mock('@/controllers/API/finetuneDatasets', () => ({ listTrainingDatasets: vi.fn(), getTrainingDatasetPreview: vi.fn() }));
vi.mock('@/controllers/request', () => ({ showApiError: vi.fn() }));

const model: TrainingCapability = { capability_id: 'text-lora', model_name: 'Text model', input_types: ['text'], training_methods: ['lora'],
    base_model_id: 3, registered: true, validation_status: 'gpu_smoke_passed' };
const props = { gpuClick: vi.fn(), onCancel: vi.fn(), onCreate: vi.fn() };
beforeEach(() => {
    vi.resetAllMocks();
    vi.mocked(listTrainingServices).mockResolvedValue([{ id: 7, server: 'Training service' }]);
    vi.mocked(discoverTrainingModels).mockResolvedValue({ models: [model] });
    vi.mocked(listTrainingDatasets).mockResolvedValue({ data: [{ id: 'dataset', version_id: 'dataset', url: 'data.json', name: 'Saved data', num: 2,
        dataset_report: { data_type: 'text', samples: 2, media: 0, sha256: 'frozen', validated: true } }], total: 1 });
    vi.mocked(getTrainingDatasetPreview).mockResolvedValue({ samples: [] });
    vi.mocked(preflightTraining).mockResolvedValue({ passed: true, checks: [] });
    vi.mocked(submitTraining).mockResolvedValue({ id: 'new-job', model_name: 'model-v1', base_model_name: 'Text model', status: 1, create_time: '' });
});
afterEach(cleanup);

it('disables checking and failed services while a healthy service remains usable and submits once', async () => {
    let finishCheck: (result: { models: TrainingCapability[] }) => void = () => undefined;
    vi.mocked(listTrainingServices).mockResolvedValue([{ id: 7, server: 'Healthy' }, { id: 8, server: 'Offline' },
        { id: 9, server: 'Old version' }, { id: 10, server: 'Empty catalog' }, { id: 11, server: 'Broken catalog' }, { id: 12, server: 'Mixed broken catalog' }]);
    vi.mocked(discoverTrainingModels).mockImplementation(id => {
        if (id === 7) return new Promise(resolve => { finishCheck = resolve; });
        if (id === 8) return Promise.reject(new Error('Connection failed'));
        if (id === 9) return Promise.reject(new ApiError({}, { message: 'Upgrade required', envelope: { status_code: 10133 } }));
        if (id === 10) return Promise.resolve({ models: [] });
        if (id === 12) return Promise.resolve({ models: [model, { ...model, input_types: ['image_text'], training_methods: null } as unknown as TrainingCapability] });
        return Promise.resolve({ models: [{ capability_id: 'broken', base_model_id: 5 } as TrainingCapability] });
    });
    render(<CreateTask {...props} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('combobox', { name: 'finetune.rtService' }));
    expect(await screen.findByRole('option', { name: /Healthy/ })).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getByText('finetune.serviceChecking')).toBeInTheDocument();
    for (const name of ['Offline', 'Old version', 'Empty catalog', 'Broken catalog', 'Mixed broken catalog']) {
        expect(screen.getByRole('option', { name: new RegExp(`^${name}`) })).toHaveAttribute('aria-disabled', 'true');
    }
    expect(screen.getAllByText('finetune.serviceUnavailable')).toHaveLength(3);
    expect(screen.getByText('finetune.serviceOutdated')).toBeInTheDocument();
    expect(screen.getByText('finetune.serviceNoUsableModels')).toBeInTheDocument();
    await user.click(screen.getByRole('option', { name: /Offline/ }));
    expect(screen.getByRole('combobox', { name: 'finetune.rtService' })).toHaveTextContent('finetune.selectRTService');
    await act(async () => { finishCheck({ models: [model] }); });
    expect(screen.getByRole('option', { name: 'Healthy' })).not.toHaveAttribute('aria-disabled', 'true');
    await user.click(screen.getByRole('option', { name: 'Healthy' }));
    await user.click(screen.getByRole('combobox', { name: 'finetune.baseModel' }));
    await user.click(screen.getByRole('option', { name: 'Text model' }));
    await user.click(screen.getByRole('combobox', { name: 'finetune.datasetExistingVersion' }));
    await user.click(screen.getByRole('option', { name: 'Saved data' }));
    const nameInput = screen.getByLabelText('finetune.finetuneModelName');
    fireEvent.change(nameInput, { target: { value: String.fromCodePoint(0x4e2d, 0x6587) } });
    await user.click(screen.getByRole('button', { name: 'finetune.checkAndCreate' }));
    const nameError = screen.getByRole('alert');
    expect(nameError.parentElement).toContainElement(nameInput);
    expect(nameInput).toHaveAccessibleErrorMessage('finetune.modelNameHint');
    expect(nameInput).toHaveFocus();
    expect(screen.getAllByText('finetune.modelNameHint')).toHaveLength(1);
    expect(preflightTraining).not.toHaveBeenCalled();
    fireEvent.change(nameInput, { target: { value: '1' } });
    expect(nameInput).toHaveAccessibleErrorMessage('finetune.modelNameHint');
    fireEvent.change(nameInput, { target: { value: 'model-v1' } });
    expect(nameInput).not.toHaveAttribute('aria-invalid', 'true');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'finetune.checkAndCreate' }));
    await waitFor(() => expect(submitTraining).toHaveBeenCalledOnce());
    expect(submitTraining).toHaveBeenCalledWith(expect.objectContaining({ server: 7, model_name: 'model-v1' }));
    expect(discoverTrainingModels).toHaveBeenCalledTimes(6);
    expect(discoverTrainingModels).toHaveBeenCalledWith(7, { showError: false, timeout: 10000 });
    expect(showApiError).not.toHaveBeenCalled();
});

it('allows a recovered service after rechecking and clears its selection when it fails again', async () => {
    vi.mocked(discoverTrainingModels).mockRejectedValueOnce(new Error('Offline')).mockResolvedValueOnce({ models: [model] })
        .mockRejectedValueOnce(new Error('Offline again'));
    const view = render(<CreateTask {...props} servicesVersion={0} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('combobox', { name: 'finetune.rtService' }));
    expect(await screen.findByRole('option', { name: /Training service/ })).toHaveAttribute('aria-disabled', 'true');
    expect(await screen.findByText('finetune.serviceUnavailable')).toBeInTheDocument();
    await user.keyboard('{Escape}');
    view.rerender(<CreateTask {...props} servicesVersion={1} />);
    await waitFor(() => expect(discoverTrainingModels).toHaveBeenCalledTimes(2));
    await user.click(screen.getByRole('combobox', { name: 'finetune.rtService' }));
    await user.click(await screen.findByRole('option', { name: 'Training service' }));
    await user.click(screen.getByRole('combobox', { name: 'finetune.baseModel' }));
    await user.click(screen.getByRole('option', { name: 'Text model' }));
    view.rerender(<CreateTask {...props} servicesVersion={2} />);
    await waitFor(() => expect(discoverTrainingModels).toHaveBeenCalledTimes(3));
    expect(screen.getByRole('combobox', { name: 'finetune.rtService' })).toHaveTextContent('finetune.selectRTService');
    expect(screen.getByRole('combobox', { name: 'finetune.baseModel' })).toHaveAttribute('aria-disabled', 'true');
    await user.click(screen.getByRole('combobox', { name: 'finetune.rtService' }));
    expect(await screen.findByRole('option', { name: /Training service/ })).toHaveAttribute('aria-disabled', 'true');
});

it('ignores an earlier capability response after a new service check has failed', async () => {
    let finishOldCheck: (result: { models: TrainingCapability[] }) => void = () => undefined;
    vi.mocked(discoverTrainingModels).mockImplementationOnce(() => new Promise(resolve => { finishOldCheck = resolve; }))
        .mockRejectedValueOnce(new Error('Current check failed'));
    const view = render(<CreateTask {...props} servicesVersion={0} />);
    await waitFor(() => expect(discoverTrainingModels).toHaveBeenCalledTimes(1));
    view.rerender(<CreateTask {...props} servicesVersion={1} />);
    await waitFor(() => expect(discoverTrainingModels).toHaveBeenCalledTimes(2));
    const user = userEvent.setup();
    await user.click(screen.getByRole('combobox', { name: 'finetune.rtService' }));
    expect(await screen.findByText('finetune.serviceUnavailable')).toBeInTheDocument();
    await act(async () => { finishOldCheck({ models: [model] }); });
    expect(screen.getByRole('option', { name: /Training service/ })).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getByText('finetune.serviceUnavailable')).toBeInTheDocument();
});

it('keeps a healthy image service selectable when the current data type is text', async () => {
    vi.mocked(discoverTrainingModels).mockResolvedValue({ models: [{ ...model, input_types: ['image_text'] }] });
    render(<CreateTask {...props} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole('combobox', { name: 'finetune.rtService' }));
    await user.click(await screen.findByRole('option', { name: 'Training service' }));
    expect(screen.getByRole('combobox', { name: 'finetune.baseModel' })).toHaveAttribute('aria-disabled', 'true');
    await user.click(screen.getByLabelText('finetune.type_image_text'));
    expect(screen.getByRole('combobox', { name: 'finetune.baseModel' })).not.toHaveAttribute('aria-disabled', 'true');
    expect(discoverTrainingModels).toHaveBeenCalledOnce();
});
