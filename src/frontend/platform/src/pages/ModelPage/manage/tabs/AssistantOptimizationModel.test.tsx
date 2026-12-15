import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { getAssistantModelEnvelope, updateAssistantModelConfig } from '@/controllers/API/finetune';
import { AssistantOptimizationModel } from './AssistantOptimizationModel';

vi.mock('@/controllers/API/finetune', () => ({ getAssistantModelEnvelope: vi.fn(), updateAssistantModelConfig: vi.fn() }));
it('saves only the original auto_llm slot and retains its other properties', async () => {
    vi.mocked(getAssistantModelEnvelope).mockResolvedValue({ data: { auto_llm: { model_id: '1', temperature: 0.8 }, llm_list: [{ model_id: '9' }] }, inherited_from_root: false, fallback_blocked: false });
    vi.mocked(updateAssistantModelConfig).mockResolvedValue(undefined);
    render(<AssistantOptimizationModel options={[{ value: 'p', label: 'Provider', children: [{ value: '1', label: 'First' }, { value: '2', label: 'Second' }] }]} />);
    await screen.findByText('First');
    fireEvent.click(screen.getByRole('combobox'));
    fireEvent.click(await screen.findByRole('option', { name: 'Second' }));
    fireEvent.click(screen.getByRole('button', { name: 'model.saveOptimizationModel' }));
    await waitFor(() => expect(updateAssistantModelConfig).toHaveBeenCalledWith({ auto_llm: { model_id: '2', temperature: 0.8 } }));
});
