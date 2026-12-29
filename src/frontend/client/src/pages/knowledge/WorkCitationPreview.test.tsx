import { StrictMode } from 'react';
import { act, render, screen } from '@testing-library/react';
import http, { platformAuth } from '~/api/request';
import { WorkCitationPreview } from './WorkCitationPreview';

jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/api/request', () => ({ __esModule: true, default: { post: jest.fn() }, platformAuth: { subscribe: jest.fn(() => () => undefined) } }));
jest.mock('./FilePreview', () => ({
  __esModule: true,
  default: (props: Record<string, unknown>) => props.fileType === 'md'
    ? <article><p>Earlier passage</p><p>Chosen passage</p><p>End of document</p></article>
    : <output data-testid="file">{JSON.stringify(props)}</output>,
}));

const ticket = 'x'.repeat(43);
const box = { page: 2, bbox: [20, 30, 40, 50] };
const grant = {
  detail: {
    type: 'rag', citationId: 'knowledgeSearch_test',
    sourcePayload: {
      documentName: 'Guide.pdf', knowledgeName: 'Docs', folderPath: ['Manual'],
      items: [
        { itemId: 'first', content: 'Earlier passage', bbox: JSON.stringify({ chunk_bboxes: [{ ...box, page: 0 }] }) },
        { itemId: 'second', content: 'Chosen passage', bbox: JSON.stringify({ chunk_bboxes: [box] }) },
      ],
    },
  },
  itemId: 'second', page: 3, versionState: 'same', previewUrl: '/preview/guide.pdf',
};
const post = jest.mocked(http.post);

beforeEach(() => {
  window.history.replaceState({}, '', '/workspace/knowledge/work-citation#ticket=' + ticket);
  post.mockReset();
});
async function preview(data: unknown) {
  post.mockImplementation(async () => {
    expect(location.hash).toBe('');
    return { status_code: 200, data };
  });
  render(<StrictMode><WorkCitationPreview /></StrictMode>);
  return JSON.parse((await screen.findByTestId('file')).textContent || '{}');
}

it('consumes the fragment once and highlights only the second fragment without download', async () => {
  expect(await preview(grant)).toMatchObject({
    fileUrl: location.origin + grant.previewUrl, targetBBox: box, highlightBboxes: [box], allowDownload: false,
  });
  expect(post).toHaveBeenCalledTimes(1);
  expect(post).toHaveBeenCalledWith('/api/v1/citations/work-preview/redeem', { ticket }, expect.any(Object));
  expect(screen.getByText(/Docs.*Manual/)).toBeTruthy();
  expect(screen.queryByText('Earlier passage')).toBeNull();
});

it.each(['changed', 'unknown'])('disables stale position and preserves the excerpt for %s versions', async versionState => {
  const props = await preview({ ...grant, versionState });
  expect(props.highlightBboxes).toEqual([]);
  expect(props.targetBBox).toBeNull();
  expect(props.initialPage).toBeFalsy();
  expect(screen.getByText('Chosen passage')).toBeTruthy();
  expect(screen.getByText('work_citation.' + versionState)).toBeTruthy();
});

it.each([3, null])('uses the one-based page or reports that the excerpt could not be located (%s)', async page => {
  const sourcePayload = { ...grant.detail.sourcePayload, items: [{ itemId: 'second', content: 'Chosen passage' }] };
  const props = await preview({ ...grant, page, detail: { ...grant.detail, sourcePayload } });
  if (page) expect(props.initialPage).toBe(page);
  else {
    expect(screen.getByText('Chosen passage')).toBeTruthy();
    expect(screen.getByText('shared:citations.com_citation.locate_missed')).toBeTruthy();
  }
});

it.each([
  [{ reason: 'forbidden', ...grant }, 'work_citation.forbidden'],
  [{ reason: 'expired' }, 'work_citation.expired'],
  [{ reason: 'retryable' }, 'work_citation.retryable'],
  [{ ...grant, itemId: 'other' }, 'shared:citations.com_citation.preview_unavailable'],
  [{ ...grant, previewUrl: 'javascript:alert(1)' }, 'shared:citations.com_citation.preview_unavailable'],
])('fails closed when a ticket is denied or unusable %#', async (data, key) => {
  post.mockResolvedValue({ status_code: 200, data });
  render(<WorkCitationPreview />);
  expect(await screen.findByText(String(key))).toBeTruthy();
  expect(screen.queryByTestId('file')).toBeNull();
  expect(document.body.textContent).not.toMatch(/Docs|Guide|passage/);
});

it('rejects a non-ticket fragment without contacting the server', async () => {
  history.replaceState({}, '', '#ticket=https://evil.test/');
  render(<WorkCitationPreview />);
  expect(await screen.findByText('shared:citations.com_citation.preview_unavailable')).toBeTruthy();
  expect(post).not.toHaveBeenCalled();
  expect(location.hash).toBe('');
});

it('preserves the signed object query via the workspace proxy with a deployment prefix', async () => {
  history.replaceState({}, '', '/prefix/workspace/knowledge/work-citation#ticket=' + ticket);
  const previewUrl = '/object/custom-bucket/doc.pdf?X-Amz-Credential=abc%2Ftest&X-Amz-Signature=xyz%2B123';
  expect((await preview({ ...grant, previewUrl })).fileUrl).toBe(location.origin + '/prefix/workspace' + previewUrl);
});

it('discards a late grant after a different account signs in', async () => {
  let resolve!: (reply: unknown) => void;
  post.mockImplementation(() => new Promise(done => { resolve = done; }));
  render(<WorkCitationPreview />);
  const notify = jest.mocked(platformAuth.subscribe).mock.calls[0][0];
  await act(async () => {
    notify({ type: 'login', session: 'other' });
    resolve({ status_code: 200, data: grant });
  });
  expect(screen.queryByTestId('file')).toBeNull();
  expect(screen.getByText('work_citation.forbidden')).toBeTruthy();
});

it('clears rendered content on logout, keeping the active preview during refresh', async () => {
  await preview(grant);
  const notify = jest.mocked(platformAuth.subscribe).mock.calls.at(-1)![0];
  act(() => notify({ type: 'refresh', session: 'same' }));
  expect(screen.getByTestId('file')).toBeTruthy();
  act(() => notify({ type: 'logout', session: 'same' }));
  expect(screen.queryByTestId('file')).toBeNull();
  expect(document.body.textContent).not.toMatch(/Docs|Guide|passage/);
});

it('uses the shared text locator to scroll only to the selected Markdown paragraph', async () => {
  const originalScroll = HTMLElement.prototype.scrollIntoView;
  const scroll = jest.fn();
  HTMLElement.prototype.scrollIntoView = scroll;
  try {
    post.mockResolvedValue({ data: { ...grant, previewUrl: '/preview/guide.md' } });
    render(<WorkCitationPreview />);
    const target = await screen.findByText('Chosen passage');
    expect(target).toHaveAttribute('data-cite-hit', 'true');
    expect(screen.getByText('Earlier passage')).not.toHaveAttribute('data-cite-hit');
    expect(scroll.mock.contexts[0]).toBe(target);
  } finally {
    HTMLElement.prototype.scrollIntoView = originalScroll;
  }
});
