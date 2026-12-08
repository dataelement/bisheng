import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import KnowledgeQaSelectItem from './KnowledgeQaSelectItem';

vi.mock('@/components/bs-comp/selectComponent/useKnowledgeCandidates', () => ({
    useKnowledgeCandidates: () => ({
        options: [{ value: 42, label: 'QA Library' }],
        refresh: vi.fn(),
        search: vi.fn(),
        loadMore: vi.fn(),
    }),
}));
vi.mock('../../hooks/useKnowledgeReferenceErrors', () => ({
    useKnowledgeReferenceErrors: () => [],
}));

afterEach(cleanup);

function renderField() {
    const data = { key: 'qa_knowledge', value: [] as Array<{ key: number | string; label: string }>, required: true };
    render(
        <div className="react-flow">
            <KnowledgeQaSelectItem nodeId="qa_retriever_1" data={data} i18nPrefix="qa."
                onValidate={() => undefined} onVarEvent={() => undefined}
                onChange={(value: typeof data.value) => { data.value = value; }} />
            <div onPointerDown={(event) => event.stopPropagation()}>Canvas</div>
        </div>,
    );
    const trigger = screen.getByRole('combobox');
    fireEvent.click(trigger);
    return { data, trigger };
}

it('updates the checkmark immediately when the workflow saves selections in place', () => {
    const { data } = renderField();
    const option = screen.getByRole('option', { name: 'QA Library' });

    fireEvent.click(option);
    expect(data.value).toEqual([{ key: 42, label: 'QA Library' }]);
    expect(option).toHaveAttribute('aria-selected', 'true');

    fireEvent.click(option);
    expect(data.value).toEqual([]);
    expect(option).toHaveAttribute('aria-selected', 'false');
});

it('dismisses a searched panel when the canvas consumes the outside pointer event', () => {
    const { trigger } = renderField();
    fireEvent.change(trigger, { target: { value: 'Library' } });

    fireEvent.pointerDown(screen.getByText('Canvas'));
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    expect(trigger).toHaveValue('');
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument();
});
