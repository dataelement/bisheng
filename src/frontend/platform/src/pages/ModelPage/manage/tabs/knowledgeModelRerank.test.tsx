import { fireEvent, render, screen, waitFor } from '@/test/test-utils';
import type { ReactNode } from 'react';
import { expect, it, vi } from 'vitest';
import { KnowledgeModel } from './KnowledgeModel';
import { updateKnowledgeModelConfig } from '@/controllers/API/finetune';
import { normalizeKnowledgeModelIds } from './knowledgeModelValidation';

// F002 AC-18: the knowledge model page selects the tenant's rerank model.
vi.mock('@/controllers/API/finetune', () => ({ getKnowledgeModelEnvelope: vi.fn(), updateKnowledgeModelConfig: vi.fn().mockResolvedValue({}) }));
vi.mock('../useSystemConfigEnvelope', () => ({ useSystemConfigEnvelope: () => ({ config: saved, loading: false, reload: vi.fn().mockResolvedValue(null) }) }));
vi.mock('./WorkbenchModel', () => ({ defalutPrompt: 'default' }));
vi.mock('../ModelFieldHint', () => ({ ModelFieldHint: () => null }));
vi.mock('@bisheng/ui', async importOriginal => ({
  ...await importOriginal<typeof import('@bisheng/ui')>(),
  Alert: ({ description }: { description: string }) => <p>{description}</p>,
  Button: ({ children, onClick, disabled }: { children: ReactNode; onClick?: () => void; disabled?: boolean }) => <button onClick={onClick} disabled={disabled}>{children}</button>,
  Cascader: ({ value, onChange, 'aria-label': label }: { value: unknown; onChange: (path: string[] | null) => void; 'aria-label': string }) => <button aria-label={label} onClick={() => onChange(label === 'model.rerankModel' ? ['rp', '31'] : null)}>{JSON.stringify(value)}</button>,
  Tooltip: ({ children }: { children: ReactNode }) => <>{children}</>,
  Switch: () => null, Textarea: () => null, toast: { show: vi.fn() },
}));
const llm = [{ value: 'p', label: 'p', children: [{ value: '1', label: 'm' }] }];
const rerank = [{ value: 'rp', label: 'rerank provider', children: [{ value: '30', label: 'old' }, { value: '31', label: 'new' }] }];
const saved = { embedding_model_id: '1', extract_title_model_id: '1', qa_similar_model_id: '1', asr_model_id: null, rerank_model_id: '30', abstract_enabled: true, auto_tag_enabled: true, abstract_prompt: 'a', auto_tag_prompt: 't' };

it('echoes the saved rerank model and saves the new choice', async () => {
  render(<KnowledgeModel llmOptions={llm} embeddings={llm} asrModel={[]} rerankModels={rerank} onBack={vi.fn()} />);
  const select = await screen.findByRole('button', { name: 'model.rerankModel' });
  expect(select).toHaveTextContent('30');
  fireEvent.click(select);
  fireEvent.click(screen.getByRole('button', { name: 'model.save' }));
  await waitFor(() => expect(updateKnowledgeModelConfig).toHaveBeenCalledOnce());
  expect(vi.mocked(updateKnowledgeModelConfig).mock.calls[0][0]).toMatchObject({ rerank_model_id: '31' });
});

it('flags a saved rerank model that is no longer offered, and only rerank models count', () => {
  const ids = { embedding_model_id: '1', extract_title_model_id: '1', qa_similar_model_id: '1', asr_model_id: null };
  const groups = { llmOptions: llm, embeddings: llm, asrModels: [], rerankModels: rerank };
  expect(normalizeKnowledgeModelIds({ ...ids, rerank_model_id: '99' }, groups).unavailableFields).toEqual(['rerank_model_id']);
  // An LLM id is not a rerank model.
  expect(normalizeKnowledgeModelIds({ ...ids, rerank_model_id: '1' }, groups).unavailableFields).toEqual(['rerank_model_id']);
  expect(normalizeKnowledgeModelIds({ ...ids, rerank_model_id: null }, groups).unavailableFields).toEqual([]);
});
