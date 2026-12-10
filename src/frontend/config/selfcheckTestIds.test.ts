import { readFileSync } from 'node:fs';
import { expect, it } from 'vitest';

// Guards the data-testid hooks the selfcheck UI smoke scripts rely on (F001 AC-45).
interface Entry { id?: string; file: string; match?: string }
interface Manifest { cases: { e2e: string; testids: Entry[] }[]; plumbing: Entry[] }

const root = new URL('../', import.meta.url);
const manifest = JSON.parse(readFileSync(new URL('selfcheck-testids.json', root), 'utf8')) as Manifest;
const sources = new Map<string, string>();
const read = (file: string) => {
  if (!sources.has(file)) sources.set(file, readFileSync(new URL(file, root), 'utf8'));
  return sources.get(file)!;
};
// Ids are kebab-case, so they need no regex escaping.
const quoted = (id: string) => new RegExp(`["'\`]${id}["'\`]`);

it('covers the 13 round-1 smoke cases', () => {
  expect(manifest.cases).toHaveLength(13);
});

it.each(manifest.cases.flatMap(({ e2e, testids }) => testids.map((entry) => [e2e, entry.id, entry] as const)))(
  '%s: %s',
  (_e2e, _id, { id, file, match }) => {
    const source = read(file);
    if (match) expect(source.includes(match), `${file} lost "${match}"`).toBe(true);
    else expect(quoted(id!).test(source), `${file} lost data-testid "${id}"`).toBe(true);
  },
);

it.each(manifest.plumbing.map((entry) => [entry.file, entry] as const))('%s still forwards the hook', (_file, { file, match }) => {
  expect(read(file).includes(match!), `${file} lost "${match}"`).toBe(true);
});
