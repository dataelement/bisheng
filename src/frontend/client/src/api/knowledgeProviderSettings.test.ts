/**
 * The creation preset now freezes WeKnora's splitter fields too (strategy,
 * separator priority, parent-child chunks). Two things must hold: the client
 * refuses a selection WeKnora would reject, and the reviewed summary may be
 * compared to the selection even though `separators` arrives as a new array.
 */
import {
  CHUNK_STRATEGIES, DEFAULT_SEPARATORS, MAX_SEPARATORS,
  isChunking, isCompleteSelection, previewProviderPreset,
} from './knowledgeProviderSettings';

const mockPostResponse = jest.fn();

jest.mock('./request', () => ({
  __esModule: true,
  default: { postResponse: (...args: unknown[]) => mockPostResponse(...args) },
  prepareBrowserHeaders: jest.fn(),
}));

const chunking = {
  chunk_strategy: '',
  separators: [...DEFAULT_SEPARATORS],
  parent_child: false,
  parent_chunk_size: 4096,
  child_chunk_size: 384,
} as const;

const selection = {
  summary_model_id: 's', embedding_model_id: 'e', vision_model_id: 'v',
  chunk_size: 512, overlap: 64,
  ...chunking,
  extract_template_kb_id: 'tpl',
};

const config = {
  type: 'document', model_policy: 'bisheng-v1', preset_revision: 1,
  summary_model_id: 's', summary_version: 's1',
  embedding_model_id: 'e', embedding_version: 'e1', embedding_dimension: 8,
  vision_model_id: 'v', vision_version: 'v1',
  wiki_model_id: null, tag_model_id: null,
  chunk_size: 512, overlap: 64,
  vector_index_enabled: true, keyword_index_enabled: true, wiki_enabled: true,
  entities_enabled: true, multimodal_enabled: true, auto_tag_enabled: true,
};

describe('isChunking', () => {
  it('accepts the defaults that reproduce WeKnora', () => {
    expect(isChunking(chunking)).toBe(true);
    expect(CHUNK_STRATEGIES).toEqual(['', 'auto', 'heading', 'heuristic', 'recursive', 'legacy']);
  });

  it.each<[Record<string, unknown>, string]>([
    [{ chunk_strategy: 'semantic' }, 'unknown strategy'],
    [{ separators: [] }, 'no separators at all'],
    [{ separators: [''] }, 'a blank separator'],
    [{ separators: Array.from({ length: MAX_SEPARATORS + 1 }, (_, i) => `s${i}`) }, 'too many'],
    [{ parent_child: 'yes' }, 'non-boolean parent-child'],
    [{ parent_chunk_size: 128, child_chunk_size: 256 }, 'child larger than parent'],
    [{ parent_chunk_size: 0 }, 'zero parent size'],
    [{ child_chunk_size: 10001 }, 'child above the provider cap'],
  ])('rejects %j (%s)', (change) => {
    expect(isChunking({ ...chunking, ...change })).toBe(false);
  });

  it('allows an empty separator list only when reading an older space', () => {
    // A space created before these fields existed reports no separators.
    expect(isChunking({ ...chunking, separators: [] }, false)).toBe(true);
    expect(isChunking({ ...chunking, separators: [] }, true)).toBe(false);
  });
});

describe('isCompleteSelection', () => {
  it('accepts a selection with chunking', () => {
    expect(isCompleteSelection(selection)).toBe(true);
  });

  it('refuses to preview a selection the provider cannot accept', () => {
    expect(isCompleteSelection({ ...selection, separators: [''] })).toBe(false);
    expect(isCompleteSelection({ ...selection, parent_chunk_size: 128, child_chunk_size: 256 })).toBe(false);
    expect(isCompleteSelection({ ...selection, chunk_strategy: 'semantic' as never })).toBe(false);
  });

  it('treats blank separator rows as absent before previewing', () => {
    // The form keeps a blank row while the user is still typing; it is dropped
    // in toSelection, so a non-empty remainder is what reaches this check.
    expect(isCompleteSelection({ ...selection, separators: ['\n\n', ''] })).toBe(false);
  });
});

describe('previewProviderPreset chunking comparison', () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  it('compares separators by content, not by array identity', async () => {
    mockPostResponse.mockResolvedValue({
      headers: { 'x-management-tenant': '1' },
      data: {
        status_code: 200,
        data: { ...config, ...chunking, separators: ['\n\n', '\n', '。', '！', '？', ';', '；'] },
      },
    });
    await expect(previewProviderPreset(selection as never)).resolves.toBeTruthy();
  });

  it('rejects a summary whose separators differ from the reviewed selection', async () => {
    mockPostResponse.mockResolvedValue({
      headers: { 'x-management-tenant': '1' },
      data: { status_code: 200, data: { ...config, ...chunking, separators: ['\n\n'] } },
    });
    await expect(previewProviderPreset(selection as never)).rejects.toThrow('Unverified preset');
  });

  it('rejects a summary that drops parent-child chunking', async () => {
    const withParentChild = { ...selection, parent_child: true, parent_chunk_size: 2048, child_chunk_size: 256 };
    mockPostResponse.mockResolvedValue({
      headers: { 'x-management-tenant': '1' },
      data: { status_code: 200, data: { ...config, ...chunking, separators: [...DEFAULT_SEPARATORS] } },
    });
    await expect(previewProviderPreset(withParentChild as never)).rejects.toThrow('Unverified preset');
  });
});
