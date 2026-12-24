import { fireEvent, render } from '@testing-library/react';
import { renderDeliverableLink } from './DeliverableLink';

jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));

describe('renderDeliverableLink', () => {
    it('opens a matched deliverable in the preview', () => {
        const onPreview = jest.fn();
        const file = { file_name: 'report.md' };
        const { getByRole } = render(<>{renderDeliverableLink('output/report.md', 'report', () => file, onPreview)}</>);
        fireEvent.click(getByRole('button', { name: 'report' }));
        expect(onPreview).toHaveBeenCalledWith(file);
    });

    it('marks a deliverable this run never produced and logs it once', () => {
        const warn = jest.spyOn(console, 'warn').mockImplementation(() => undefined);
        const { getByText, queryByRole } = render(<>{renderDeliverableLink('output/missing.md', 'missing', () => undefined, jest.fn())}</>);
        expect(getByText('com_linsight_deliverable_not_generated')).toBeTruthy();
        expect(queryByRole('button')).toBeNull();
        expect(warn).toHaveBeenCalledTimes(1);
        warn.mockRestore();
    });

    it('leaves other links to the default renderer', () => {
        expect(renderDeliverableLink('https://example.com', 'site', () => undefined, jest.fn())).toBeUndefined();
    });
});
