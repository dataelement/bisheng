import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import SqlConfigItem from './SqlConfigItem';

vi.mock('react-i18next', () => ({
    useTranslation: () => ({ t: (key: string) => key }),
}));

afterEach(cleanup);

function setup(engine: string, open = true) {
    const value = { database_engine: engine, db_name: 'REPORTS', db_username: 'reader', open };
    const onChange = vi.fn();
    render(<SqlConfigItem data={{ value }} onChange={onChange} onValidate={vi.fn()} />);
    return { value, onChange };
}

it('keeps existing connection fields when selecting DM8 and shows read-only guidance', async () => {
    const { value, onChange } = setup('mysql');
    expect(screen.getByText('sqlReadOnlyHint')).toBeInTheDocument();
    expect(screen.getByText('dbName')).toBeInTheDocument();
    const select = screen.getByRole('combobox');
    expect(select).toHaveTextContent('MySQL');
    fireEvent.keyDown(select, { key: 'ArrowDown' });
    fireEvent.click(await screen.findByRole('option', { name: 'dmEngine' }));
    expect(onChange).toHaveBeenCalledWith({ ...value, database_engine: 'DM8' });
    expect(screen.getByText('dmSchema')).toBeInTheDocument();
});

it.each(['dm', 'dm8', 'DM8'])('recognizes saved %s connections without rewriting them', engine => {
    const { onChange } = setup(engine);
    expect(screen.getByText('dmSchema')).toBeInTheDocument();
    expect(screen.getByDisplayValue('REPORTS')).toBeInTheDocument();
    expect(onChange).not.toHaveBeenCalled();
});

it('does not display database settings when disabled', () => {
    setup('MySQL', false);
    expect(screen.queryByText('sqlReadOnlyHint')).not.toBeInTheDocument();
});
