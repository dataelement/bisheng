import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import SqlConfigItem from './SqlConfigItem';

vi.mock('react-i18next', () => ({
    useTranslation: () => ({ t: (key: string) => key }),
}));

vi.mock('@/components/bs-comp/dataSource/DataSourceField', () => ({ DataSourceField: () => <p>source-field</p> }));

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

it('keeps a node saved before data sources on its own connection', () => {
    setup('MySQL');
    expect(screen.queryByText('source-field')).not.toBeInTheDocument();
    expect(screen.getByText('dataSource:app.manualHint')).toBeInTheDocument();
});

it.each([['', 'data_source'], ['db:3306', 'manual']])('switching on with address "%s" starts as %s', (db_address, mode) => {
    const onChange = vi.fn();
    render(<SqlConfigItem data={{ value: { open: false, database_engine: 'mysql', db_address } }} onChange={onChange} onValidate={vi.fn()} />);
    fireEvent.click(screen.getByRole('switch'));
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ open: true, mode }));
});

it('keeps both settings while switching and refuses to run without a data source', () => {
    const onChange = vi.fn();
    const onValidate = vi.fn();
    render(<SqlConfigItem data={{ value: { open: true, mode: 'manual', database_engine: 'mysql', db_address: 'db:3306' } }} onChange={onChange} onValidate={onValidate} />);
    fireEvent.click(screen.getByRole('radio', { name: 'dataSource:app.modeSource' }));
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ mode: 'data_source', db_address: 'db:3306' }));
    const validate = onValidate.mock.calls.map(([call]) => call).filter((call) => call.length === 0 && call.toString().includes('usesSource')).at(-1);
    expect(validate()).toBe('dataSource:app.sourceRequired');
});
