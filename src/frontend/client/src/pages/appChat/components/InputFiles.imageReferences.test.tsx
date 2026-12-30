import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createRef } from 'react';
import { assistantImages, moveImage, workspaceImages, type ReferenceImage } from '~/components/Chat/attachments/imageReferences';
import InputFiles from './InputFiles';

jest.mock('~/api/apps', () => ({ uploadChatFile: jest.fn() }));
jest.mock('~/hooks/useLocalize', () => ({
  __esModule: true,
  default: () => (key: string, options?: { number: number }) => options?.number ? 'Image ' + options.number : key,
}));
jest.mock('~/Providers', () => ({ useToastContext: () => ({ showToast: jest.fn() }) }));
jest.mock('~/components/svg', () => ({ AttachmentIcon: () => null }));
jest.mock('~/components/Chat/attachments/UploadAttachmentThumbnail', () => ({ FileUploadThumbnail: () => null }));
jest.mock('~/components/Linsight/Artifacts/artifactUtils', () => ({
  resolveArtifactFileUrl: () => Promise.resolve('https://private.test/image?secret=private'),
}));
jest.mock('~/api/assistantRuntime', () => ({
  getAssistantRuntimeFile: () => Promise.resolve({ file_id: 'saved', file_name: 'cup.png', content_hash: 'hash', file_url: '/api/v1/assistant/runtime/files/saved' }),
  getAssistantRuntimeFileContent: () => Promise.resolve(new Blob(['image'])),
}));

beforeEach(() => {
  URL.createObjectURL = jest.fn(() => 'blob:preview');
  URL.revokeObjectURL = jest.fn();
});

function setup(choices: ReferenceImage[]) {
  const input = createRef<{ upload: (files: File[]) => void }>();
  const onChange = jest.fn();
  const upload = jest.fn().mockResolvedValue({ filepath: '/uploads/cup', file_id: 'local' });
  const props = {
    ref: input, v: 'v1', showVoice: false, accepts: '.png,.pdf', size: 5,
    onChange, uploadFile: upload, hideTrigger: true, imageChoices: choices,
  };
  render(<InputFiles {...props} />);
  return { input, onChange, upload };
}

const workspace = {
  file_id: 'copy', file_name: 'cup.png', file_url: 'linsight/final_result/v3/cup.png',
  file_path: '/output/products/cup.png', workspaceFileId: 'live', versionId: 'v3',
};

it('AC-07/08 lets a local and workspace image share a name and sends the visible order after reordering and removal', async () => {
  const { input, onChange, upload } = setup(workspaceImages([workspace], 'chat'));
  const local = new File(['test'], 'cup.png', { type: 'image/png' });
  await act(async () => input.current?.upload([local]));
  await screen.findByText('imageReferences.notice');
  fireEvent.click(screen.getByText('imageReferences.choose'));
  await waitFor(() => expect(screen.getByText('imageReferences.add')).not.toBeDisabled());
  expect(screen.getByText(/products/)).toBeInTheDocument();
  fireEvent.click(screen.getByText('imageReferences.add'));
  fireEvent.click(screen.getByText('imageReferences.done'));
  expect(upload).toHaveBeenCalledTimes(1);
  const uploaded = expect.objectContaining({ file_id: 'local' });
  const reused = expect.objectContaining({ workspace_file_id: 'copy', workspace_version_id: 'v3' });
  expect(onChange).toHaveBeenLastCalledWith([uploaded, reused]);
  fireEvent.click(screen.getByRole('button', { name: 'Image 2 · imageReferences.earlier' }));
  expect(onChange).toHaveBeenLastCalledWith([reused, uploaded]);
  fireEvent.click(screen.getByRole('button', { name: 'Image 2 · imageReferences.remove' }));
  expect(onChange).toHaveBeenLastCalledWith([reused]);
});

it('AC-17/18 reuses an assistant result by stable id and content hash without another upload', async () => {
  const choices = assistantImages([{ kind: 'assistant', files: [{
    name: 'cup.png', id: 'saved', contentHash: 'hash', raw: { file_url: '/api/v1/assistant/runtime/files/saved' },
  }] }] as never);
  const { onChange, upload } = setup(choices);
  fireEvent.click(screen.getByText('imageReferences.choose'));
  await waitFor(() => expect(screen.getByText('imageReferences.add')).not.toBeDisabled());
  fireEvent.click(screen.getByText('imageReferences.add'));
  expect(upload).not.toHaveBeenCalled();
  expect(onChange).toHaveBeenLastCalledWith([expect.objectContaining({
    file_id: 'saved', file_name: 'cup.png', content_hash: 'hash',
  })]);
});

it('AC-17 keeps the source of a generated assistant image when attached on a later turn', () => {
  const file = { name: 'cup.png', id: 'saved', contentHash: 'hash', raw: { file_url: '/api/v1/assistant/runtime/files/saved' } };
  expect(assistantImages([
    { kind: 'assistant', files: [file] },
    { kind: 'user', files: [file] },
  ] as never)).toMatchObject([{ id: 'saved', source: 'generated' }]);
});

it('AC-19 does not send a partial set when an image upload fails', async () => {
  const { input, onChange, upload } = setup([]);
  upload.mockRejectedValueOnce(new Error());
  await act(async () => input.current?.upload([
    new File(['a'], 'first.png', { type: 'image/png' }),
    new File(['b'], 'second.png', { type: 'image/png' }),
  ]));
  await screen.findByText('com_ui_retry');
  expect(onChange.mock.calls.every(([value]) => value === null)).toBe(true);
  fireEvent.click(screen.getByText('com_ui_delete'));
  expect(onChange).toHaveBeenLastCalledWith([expect.objectContaining({ name: 'second.png' })]);
});

it('AC-08/19 retries in place without making an incomplete set available to send', async () => {
  const { input, onChange, upload } = setup([]);
  upload.mockRejectedValueOnce(new Error());
  await act(async () => input.current?.upload([
    new File(['a'], 'first.png', { type: 'image/png' }),
    new File(['b'], 'second.png', { type: 'image/png' }),
  ]));
  fireEvent.click(await screen.findByText('com_ui_retry'));
  await waitFor(() => expect(upload).toHaveBeenCalledTimes(3));
  expect(onChange.mock.calls.filter(([value]) => value !== null)).toEqual([[[
    expect.objectContaining({ name: 'first.png' }), expect.objectContaining({ name: 'second.png' }),
  ]]]);
});

it('AC-19 rejects the whole local selection if an image exceeds the upload limit', async () => {
  const { input, onChange, upload } = setup([]);
  const large = new File(['large'], 'first.png', { type: 'image/png' });
  Object.defineProperty(large, 'size', { value: 6 * 1024 * 1024 });
  await act(async () => input.current?.upload([large, new File(['b'], 'second.png', { type: 'image/png' })]));
  expect(upload).not.toHaveBeenCalled();
  expect(onChange).not.toHaveBeenCalled();
});

it('AC-08/21 keeps document slots intact and rejects URL-only and foreign attachments', () => {
  const files = ['a.png', 'note.pdf', 'b.png'].map(name => ({ id: name, name }));
  expect(moveImage(files, 'a.png', 1)).toEqual([files[2], files[1], files[0]]);
  const failed = { id: 'bad', name: 'bad.png', uploadError: 'unavailable' };
  expect(moveImage([files[0], failed, files[2]], 'b.png', -1)).toEqual([files[2], failed, files[0]]);
  expect(workspaceImages([
    { ...workspace, file_id: 'https://storage.test/file', workspaceFileId: undefined },
    { ...workspace, attachment: { conversationId: 'foreign', fileId: 'copy' } },
  ], 'chat')).toEqual([]);
});
