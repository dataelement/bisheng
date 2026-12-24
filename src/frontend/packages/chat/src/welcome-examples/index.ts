import catalog from './catalog.json';

/** One example on the chat landing page; also the shape stored in the workbench settings. */
export interface WelcomeExample {
  id: string;
  title: string;
  prompt: string;
  deepResearch: boolean;
  /** Glyph name drawn by the client; absent on examples an administrator added. */
  icon?: string | null;
}

export interface WelcomeExamplesSettings {
  enabled: boolean;
  /** null = the built-in examples, titled in each user's own language. */
  items: WelcomeExample[] | null;
}

const BATCH_SIZE = 4;

function titleLanguage(language: string): 'zh-Hans' | 'ja' | 'en' {
  if (language.startsWith('zh')) return 'zh-Hans';
  return language.startsWith('ja') ? 'ja' : 'en';
}

function defaultBatches(language: string): WelcomeExample[][] {
  const lang = titleLanguage(language);
  const byId = new Map(catalog.examples.map(({ titles, ...example }) => [example.id, { ...example, title: titles[lang] }]));
  return catalog.batches.map((ids) => ids.map((id) => byId.get(id)!));
}

/** The built-in examples in display order, each listed once. */
export function getDefaultWelcomeExamples(language: string): WelcomeExample[] {
  return [...new Set(defaultBatches(language).flat())];
}

/** Batches to show on the landing page; empty when the section is hidden. */
export function getWelcomeExampleBatches(
  settings: WelcomeExamplesSettings | null | undefined,
  language: string,
): WelcomeExample[][] {
  if (settings?.enabled === false) return [];
  const items = settings?.items;
  if (!items) return defaultBatches(language);
  return Array.from({ length: Math.ceil(items.length / BATCH_SIZE) }, (_, index) =>
    items.slice(index * BATCH_SIZE, (index + 1) * BATCH_SIZE));
}
