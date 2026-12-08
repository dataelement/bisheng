export const VISIBLE_KNOWLEDGE_ACCESS_STALE_TIME = 30_000;

type VisibleAccess = { user: object; token: string | undefined; updatedAt: number; allowed: boolean };
const visibleAccess = new WeakMap<object, VisibleAccess>();

/** Only live server-list objects carry this hint; JSON-restored selections do not. */
export function rememberVisibleKnowledgeSpaces(spaces: object[], user: object, token: string | undefined) {
  const access = { user, token, updatedAt: Date.now(), allowed: true };
  spaces.forEach((space) => visibleAccess.set(space, { ...access }));
}

export function selectVisibleKnowledgeSpace(space: { id: string | number; name: string }) {
  const selection = { id: String(space.id), name: space.name, type: 'space' as const };
  const access = visibleAccess.get(space);
  if (access) visibleAccess.set(selection, access);
  return selection;
}

export function getVisibleKnowledgeAccess(selection: object, user: object | undefined, token: string | undefined) {
  const access = visibleAccess.get(selection);
  return access && access.user === user && access.token === token
    && Date.now() - access.updatedAt < VISIBLE_KNOWLEDGE_ACCESS_STALE_TIME
    ? access : undefined;
}

/** A later explicit check overrides the earlier list hint, including revocation. */
export function updateVisibleKnowledgeAccess(selection: object, allowed: boolean) {
  const access = visibleAccess.get(selection);
  if (access) access.allowed = allowed;
}
