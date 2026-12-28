import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useAssistantStore } from '@/store/assistantStore';
import type { AssistantDetail } from '@/types/assistant';
import Setting from '../Setting';
import { summarizeDataSource, summarizeKnowledge, summarizeOpening } from '../settingSummary';

vi.mock('@/components/Pro/security/AssistantSetting', () => ({ default: () => null }));
vi.mock('@/components/bs-comp/dataSource/DataSourceField', () => ({ DataSourceField: () => null }));
vi.mock('@/components/bs-comp/selectComponent/knowledge', () => ({ default: () => null }));
vi.mock('@/components/bs-comp/sheets/ToolsSheet', () => ({ default: ({ children }: { children: React.ReactNode }) => children }));
vi.mock('../ModelSelect', () => ({ default: ({ invalid }: { invalid?: boolean }) => <div data-testid="model" data-invalid={String(!!invalid)} /> }));
vi.mock('@/components/bs-comp/formFields/AssistantSkillSelect', () => ({ AssistantSkillSelect: () => null }));
vi.mock('../Temperature', () => ({ default: () => null }));

const t = (key: string, values?: Record<string, unknown>) => values ? `${key} ${JSON.stringify(values)}` : key;
const patch = (assistant: Partial<AssistantDetail>) => useAssistantStore.setState(state => ({ assistantState: { ...state.assistantState, ...assistant } }));
const tool = (id: number, name: string) => ({ id, name, tool_key: name });
const show = (props = {}) => render(<MemoryRouter><Setting {...props} /></MemoryRouter>);

beforeEach(() => useAssistantStore.getState().destroy());
afterEach(cleanup);

describe('row summaries', () => {
    const base = useAssistantStore.getState().assistantState;

    it('AC-01: names the first knowledge base, counts the rest, and falls back to the id', () => {
        expect(summarizeKnowledge({ ...base, knowledge_list: [] }, t)).toBeNull();
        expect(summarizeKnowledge({ ...base, knowledge_list: [{ id: 7 }] }, t)).toEqual({ text: 'references.saved: 7' });
        expect(summarizeKnowledge({ ...base, knowledge_list: [{ id: 1, name: 'A' }, { id: 2, name: 'B' }, { id: 3, name: 'C' }] }, t))
            .toEqual({ text: 'A', suffix: 'build.summaryTotal {"total":3,"rest":2}' });
    });

    it('AC-01: tells all tables from chosen tables', () => {
        const source = { data_source_id: 's', data_source_name: 'Sales', identity: 'user' as const };
        expect(summarizeDataSource({ ...base, data_source_config: { ...source, table_ids: null } }, t)?.suffix).toBe('build.summaryAllTables');
        expect(summarizeDataSource({ ...base, data_source_config: { ...source, table_ids: ['a', 'b'] } }, t)?.suffix).toBe('build.summaryTables {"total":2}');
    });

    it('AC-01: shows the first written line and ignores the empty question slot', () => {
        expect(summarizeOpening({ ...base, guide_word: ' \n', guide_question: [''] }, t)).toBeNull();
        expect(summarizeOpening({ ...base, guide_word: '\nHello\nmore', guide_question: ['Q', ''] }, t))
            .toMatchObject({ text: 'Hello', suffix: 'build.summaryQuestions {"total":1}' });
        expect(summarizeOpening({ ...base, guide_word: '', guide_question: ['Q'] }, t)).toEqual({ text: 'build.summaryQuestions {"total":1}' });
    });
});

describe('setting rows', () => {
    it('AC-02: a tool can be removed without hovering, and its row reports the new state', () => {
        patch({ tool_list: [tool(1, 'Calculator'), tool(2, 'Clock')] });
        show();
        const section = screen.getByTestId('assistant-tool-section');
        expect(section).toHaveTextContent('Calculator');
        expect(within(section).queryByTestId('assistant-tool-add')).toBeNull();
        fireEvent.click(section);
        const rows = screen.getAllByTestId('assistant-tool-row');
        fireEvent.click(within(rows[0]).getByRole('button'));
        expect(useAssistantStore.getState().assistantState.tool_list).toEqual([tool(2, 'Clock')]);
        expect(section).toHaveTextContent('Clock');
        expect(section).not.toHaveTextContent('Calculator');
    });

    it('AC-11: the add button beside a row does not expand it', () => {
        show();
        fireEvent.click(screen.getByTestId('assistant-tool-add'));
        expect(screen.getByTestId('assistant-tool-section')).toHaveAttribute('data-state', 'closed');
    });

    it('keeps the model section open for the self-check, which only clicks closed sections', () => {
        show();
        expect(screen.getByTestId('assistant-model-section')).toHaveAttribute('data-state', 'open');
    });

    it('AC-06: opens the rejected row and marks the missing model', () => {
        const view = show();
        expect(screen.queryByLabelText('build.openingStatement')).toBeNull();
        view.rerender(<MemoryRouter><Setting invalid={['model', 'opening']} /></MemoryRouter>);
        expect(screen.getByLabelText('build.openingStatement')).toBeInTheDocument();
        expect(screen.getByTestId('model')).toHaveAttribute('data-invalid', 'true');
    });
});
