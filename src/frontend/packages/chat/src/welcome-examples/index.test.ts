import { expect, it } from 'vitest';
import { getDefaultWelcomeExamples, getWelcomeExampleBatches, type WelcomeExample } from './index';

const custom = (count: number): WelcomeExample[] =>
  Array.from({ length: count }, (_, i) => ({ id: `c${i}`, title: `T${i}`, prompt: 'p', deepResearch: false }));

it('falls back to the built-in batches when nothing is customised', () => {
  const builtIn = getWelcomeExampleBatches(undefined, 'en');
  expect(builtIn.map((batch) => batch.length)).toEqual([4, 4, 4]);
  expect(getWelcomeExampleBatches({ enabled: true, items: null }, 'en')).toEqual(builtIn);
});

it('hides everything when switched off or emptied', () => {
  expect(getWelcomeExampleBatches({ enabled: false, items: null }, 'en')).toEqual([]);
  expect(getWelcomeExampleBatches({ enabled: true, items: [] }, 'en')).toEqual([]);
});

it('splits a custom list into batches of four in the saved order', () => {
  const items = custom(6);
  expect(getWelcomeExampleBatches({ enabled: true, items }, 'en')).toEqual([items.slice(0, 4), items.slice(4)]);
});

it('lists each built-in example once, titled in the given language', () => {
  const examples = getDefaultWelcomeExamples('en-US');
  expect(examples).toHaveLength(10);
  expect(new Set(examples.map((example) => example.id)).size).toBe(10);
  expect(examples[0].title).toBe('Draft an event confirmation email');
  expect(getDefaultWelcomeExamples('ja')[0].title).not.toBe(examples[0].title);
});
