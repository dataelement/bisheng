import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '@bisheng/api-client';
import { IconUploadSection } from './IconUploadSection';

const mocks = vi.hoisted(() => ({ upload: vi.fn(), toast: vi.fn(), compressError: null as Error | null }));
vi.mock('@/controllers/API', () => ({ uploadLibFile: mocks.upload }));
vi.mock('@bisheng/ui', () => ({ toast: { show: mocks.toast } }));
vi.mock('compressorjs', () => ({
    default: class {
        constructor(file: File, options: { success: (result: Blob) => void; error: (error: Error) => void }) {
            queueMicrotask(() => mocks.compressError ? options.error(mocks.compressError) : options.success(file));
        }
    },
}));

const file = new File(['image'], 'logo.png', { type: 'image/png' });
const uploaded = { file_path: '/bisheng/icon/new.png', relative_path: 'icon/new.png' };
function mount(label = 'Assistant logo', image = '/old.png') {
    const onUpload = vi.fn();
    const view = render(<IconUploadSection label={label} image={image} enabled onToggle={vi.fn()} onUpload={onUpload} />);
    return { ...view, onUpload, input: view.container.querySelector('input')! };
}

beforeEach(() => { vi.resetAllMocks(); mocks.compressError = null; });
afterEach(cleanup);

describe('workbench logo upload', () => {
    it.each(['Sidebar logo', 'Assistant logo'])('uploads %s and passes the stored image to its own field', async label => {
        mocks.upload.mockResolvedValue(uploaded);
        const { input, onUpload } = mount(label);
        await userEvent.upload(input, file);
        await waitFor(() => expect(onUpload).toHaveBeenCalledWith(uploaded.file_path, uploaded.relative_path));
        const [data, config, type] = mocks.upload.mock.calls[0];
        expect(config.showError).toBe(false);
        expect(data.get('file').name).toBe('logo.png');
        expect(type).toBe('icon');
    });

    it('keeps the original logo and shows the server error, then retries the same file', async () => {
        mocks.upload.mockRejectedValueOnce(new ApiError({ status_code: 500 }, { message: 'Storage unavailable' })).mockResolvedValueOnce(uploaded);
        const { input, onUpload } = mount();
        await userEvent.upload(input, file);
        await waitFor(() => expect(mocks.toast).toHaveBeenCalledWith(expect.objectContaining({ message: 'Storage unavailable', type: 'error' })));
        expect(mocks.toast).toHaveBeenCalledTimes(1);
        expect(input).toBeEnabled();
        expect(onUpload).toHaveBeenCalledTimes(0);
        expect(screen.getByRole('presentation')).toHaveAttribute('src', '/old.png');
        await userEvent.upload(input, file);
        await waitFor(() => expect(onUpload).toHaveBeenCalledWith(uploaded.file_path, uploaded.relative_path));
        expect(mocks.upload).toHaveBeenCalledTimes(2);
    });

    it('restores the picker after an image decoding failure and accepts the same file again', async () => {
        mocks.compressError = new Error('Invalid image');
        const { input, onUpload } = mount();
        await userEvent.upload(input, file);
        await waitFor(() => expect(mocks.toast).toHaveBeenCalledWith(expect.objectContaining({ message: 'chatConfig.iconDecodeFailed', type: 'error' })));
        expect(mocks.toast).toHaveBeenCalledTimes(1);
        expect(input).toBeEnabled();
        expect(onUpload).toHaveBeenCalledTimes(0);
        expect(mocks.upload).toHaveBeenCalledTimes(0);
        mocks.compressError = null;
        mocks.upload.mockResolvedValue(uploaded);
        await userEvent.upload(input, file);
        await waitFor(() => expect(onUpload).toHaveBeenCalledWith(uploaded.file_path, uploaded.relative_path));
    });

    it.each(['transport error', 'missing URL'])('keeps the old icon and reports a %s once', async failure => {
        if (failure === 'missing URL') mocks.upload.mockResolvedValueOnce({});
        else mocks.upload.mockRejectedValueOnce(new Error('Internal diagnostics'));
        const { input, onUpload } = mount();
        await userEvent.upload(input, file);
        await waitFor(() => expect(input).toBeEnabled());
        expect(mocks.toast).toHaveBeenCalledExactlyOnceWith({ type: 'error', message: 'chatConfig.iconUploadFailed' });
        expect(screen.getByRole('presentation')).toHaveAttribute('src', '/old.png');
        expect(onUpload).not.toHaveBeenCalled();
    });

    it.each(['canceled', 'global'] as const)('does not repeat a %s notice', async kind => {
        const failure = new ApiError({ code: kind === 'canceled' ? 'ERR_CANCELED' : undefined }, { message: 'Stopped' });
        if (kind === 'global') failure.presentation = 'global';
        mocks.upload.mockRejectedValueOnce(failure);
        const { input, onUpload } = mount();
        await userEvent.upload(input, file);
        await waitFor(() => expect(input).toBeEnabled());
        expect(mocks.toast).not.toHaveBeenCalled();
        expect(onUpload).not.toHaveBeenCalled();
    });

    it('keeps the current icon while a request is in flight and restores the picker afterward', async () => {
        let resolve!: (result: typeof uploaded) => void;
        mocks.upload.mockReturnValue(new Promise(r => { resolve = r; }));
        const { input, onUpload } = mount();
        await userEvent.upload(input, file);
        expect(input).toBeDisabled();
        expect(screen.getByRole('presentation')).toHaveAttribute('src', '/old.png');
        await act(async () => resolve(uploaded));
        await waitFor(() => expect(input).toBeEnabled());
        expect(onUpload).toHaveBeenCalledTimes(1);
    });

    it('preserves an absolute uploaded image URL', () => {
        mount('Assistant logo', 'https://assets.example/logo.png');
        expect(screen.getByRole('presentation')).toHaveAttribute('src', 'https://assets.example/logo.png');
    });
});
