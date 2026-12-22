import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { getSelectableSkills } from '~/api/linsight';
import { SkillShortcuts } from './SkillShortcuts';

jest.mock('~/api/linsight', () => ({ getSelectableSkills: jest.fn() }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));

const excel = { name: 'bisheng-xlsx', display_name: 'Excel', description: '' };
const ppt = { name: 'bisheng-pptx', display_name: 'PPT', description: '' };

function renderShortcuts() {
    jest.mocked(getSelectableSkills).mockResolvedValue([ppt, excel]);
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, cacheTime: 0 } } });
    const onToggle = jest.fn();
    render(
        <QueryClientProvider client={client}>
            <SkillShortcuts selected={[ppt]} disabled={false} onToggle={onToggle} />
        </QueryClientProvider>,
    );
    return onToggle;
}

function mousePointer(type: string, clientX: number) {
    return Object.assign(new MouseEvent(type, { bubbles: true, button: 0, clientX }), {
        pointerType: 'mouse',
        pointerId: 1,
    });
}

it('shows enabled shortcuts in design order with their current selection', async () => {
    const onToggle = renderShortcuts();
    const row = await screen.findByRole('group');
    const [first, second] = within(row).getAllByRole('button');
    expect(first).toHaveTextContent('Excel');
    expect(first).toHaveAttribute('aria-pressed', 'false');
    expect(second).toHaveTextContent('PPT');
    expect(second).toHaveAttribute('aria-pressed', 'true');

    fireEvent.click(first);
    expect(onToggle).toHaveBeenCalledWith(excel);
});

it('scrolls an overflowing row on mouse drag and does not toggle a skill on release', async () => {
    const onToggle = renderShortcuts();
    const row = await screen.findByRole('group');
    const first = within(row).getByRole('button', { name: 'Excel' });
    Object.defineProperties(row, {
        scrollWidth: { value: 320 },
        clientWidth: { value: 110 },
        setPointerCapture: { value: jest.fn() },
    });

    fireEvent(first, mousePointer('pointerdown', 100));
    fireEvent(first, mousePointer('pointermove', 96));
    expect(row.scrollLeft).toBe(0);
    fireEvent(first, mousePointer('pointermove', 50));
    expect(row.scrollLeft).toBe(50);
    fireEvent(row, mousePointer('pointerup', 50));
    fireEvent.click(first, { detail: 1 });
    expect(onToggle).not.toHaveBeenCalled();

    fireEvent(first, mousePointer('pointerdown', 60));
    fireEvent(first, mousePointer('pointerup', 60));
    fireEvent.click(first, { detail: 1 });
    expect(onToggle).toHaveBeenCalledTimes(1);
});
