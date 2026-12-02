import { describe, expect, it } from 'vitest';
import { getViewerType } from './formats';

describe('getViewerType', () => {
  it('maps both markdown spellings to the markdown viewer', () => {
    // `.markdown` is a real extension in the wild; the artwork already treats it as md.
    expect(getViewerType('md')).toBe('markdown');
    expect(getViewerType('markdown')).toBe('markdown');
    expect(getViewerType('MD')).toBe('markdown');
  });

  it('keeps plain text on the text viewer', () => {
    expect(getViewerType('txt')).toBe('text');
    expect(getViewerType('log')).toBe('unsupported');
  });
});
