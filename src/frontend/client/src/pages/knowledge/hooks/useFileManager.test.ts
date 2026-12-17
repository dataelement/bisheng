/**
 * T026 — F027 §AC-17-client-补做 static guards for client SpaceDetail
 * infinite scroll.
 *
 * Why static rather than full behaviour test:
 *   `useFileManager` pulls in toast/i18n providers, query-string state, and
 *   chained useEffects that auto-load on mount. A faithful behaviour test
 *   would mock 6+ modules and still race on the auto-load effect. The
 *   critical invariants we need to protect from regression are textual —
 *   "page=1 replaces files, page>1 appends", "refresh poll doesn't advance
 *   the cursor chain", "SpaceDetail UI no longer imports PaginationBar".
 *   AST/source scan covers those without provider mocking.
 *
 * Behaviour-level testing of the append path is captured manually in the
 * F027 tasks.md §T022 checklist row for `client /workspace/knowledge/<id>`.
 */
import { readFileSync } from "fs";
import { join } from "path";

const repoRoot = join(__dirname, "..", "..", "..", "..");

function read(rel: string): string {
  return readFileSync(join(repoRoot, rel), "utf8");
}

describe("useFileManager — F027 infinite-scroll guards", () => {
  const src = read("src/pages/knowledge/hooks/useFileManager.ts");

  it("uses the shared 40-item children page default", () => {
    const apiSrc = read("src/api/knowledge.ts");
    expect(apiSrc).toMatch(/SPACE_CHILDREN_DEFAULT_PAGE_SIZE\s*=\s*40/);
    expect(src).toMatch(/useState\(SPACE_CHILDREN_DEFAULT_PAGE_SIZE\)/);
  });

  it("declares nextSearchPage state to stitch search-path append batches", () => {
    expect(src).toMatch(/const\s+\[nextSearchPage,\s*setNextSearchPage\]\s*=\s*useState\(0\)/);
  });

  it("branches loadFiles by page number: page=1 replaces, page>1 appends", () => {
    // isAppending = page > 1 is the trigger; append merges unique rows into the loaded snapshot.
    expect(src).toMatch(/const\s+isAppending\s*=\s*page\s*>\s*1/);
    expect(src).toMatch(
      /const\s+nextFiles\s*=\s*isAppending\s*\?\s*mergeFilesById\(previous,\s*filteredData\)\s*:\s*filteredData/,
    );
    expect(src).toMatch(/setFiles\(nextFiles\)/);
  });

  it("default path uses nextCursor on append, null on fresh load", () => {
    expect(src).toMatch(/cursor:\s*isAppending\s*\?\s*nextCursor\s*:\s*null/);
  });

  it("search path computes next page from nextSearchPage", () => {
    expect(src).toMatch(/isAppending\s*\?\s*nextSearchPage\s*\+\s*1\s*:\s*1/);
  });

  it("derives total from accumulated files + has_more (no per-batch setTotal)", () => {
    // useEffect that sets total from files.length + hasMore
    expect(src).toMatch(/setTotal\(files\.length\s*\+\s*\(hasMore\s*\?\s*1\s*:\s*0\)\)/);
  });

  it("5s poll uses refreshLoadedStatuses, not loadFiles(currentPage)", () => {
    // setInterval body must call the status-only refresh, not full reload
    expect(src).toMatch(/setInterval\([\s\S]*?refreshLoadedStatusesRef\.current\(\)/);
    expect(src).not.toMatch(/setInterval\([\s\S]*?loadFilesRef\.current\(currentPageRef/);
  });

  it("refreshLoadedStatuses does NOT touch nextCursor or hasMore", () => {
    // Extract the refreshLoadedStatuses callback body and assert it never
    // calls setNextCursor / setHasMore — only setFiles for the merge.
    const startIdx = src.indexOf("const refreshLoadedStatuses");
    expect(startIdx).toBeGreaterThan(-1);
    const endIdx = src.indexOf("const refreshLoadedStatusesRef", startIdx);
    expect(endIdx).toBeGreaterThan(startIdx);
    const body = src.slice(startIdx, endIdx);
    expect(body).not.toMatch(/setNextCursor\(/);
    expect(body).not.toMatch(/setHasMore\(/);
    // Must merge by id (Map keyed on String(id))
    expect(body).toMatch(/updatesById\.get\(String\(f\.id\)\)/);
    // Must prepend new rows that weren't already loaded
    expect(body).toMatch(/newRows\.length\s*>\s*0\s*\?\s*\[\.\.\.newRows,\s*\.\.\.merged\]\s*:\s*merged/);
  });

  it("refresh poll is skipped while in search state", () => {
    const startIdx = src.indexOf("const refreshLoadedStatuses");
    const endIdx = src.indexOf("const refreshLoadedStatusesRef", startIdx);
    const body = src.slice(startIdx, endIdx);
    // Early return guard: isSearching → return without fetching
    expect(body).toMatch(/if\s*\(isSearching\)\s*return/);
  });

  it("external knowledge-space-files refresh event resets to page 1", () => {
    // Structural change handler must call loadFiles(1), not the previous
    // currentPage — the accumulated tail is no longer trustworthy.
    expect(src).toMatch(/handleKnowledgeSpaceFilesRefresh[\s\S]{0,400}?loadFilesRef\.current\(1\)/);
  });

  it("waits for the resolved space role before loading children", () => {
    expect(src).toMatch(
      /if\s*\(!enabled\s*\|\|\s*!activeSpace\?\.id\s*\|\|\s*!activeSpace\.role\)\s*return\s*\[\]/,
    );
  });

  it("funnels space readiness changes through one reload token", () => {
    const startIdx = src.indexOf("// Reload files whenever active space");
    const endIdx = src.indexOf("// Reload files when folder navigation", startIdx);
    const resetEffect = src.slice(startIdx, endIdx);

    expect(resetEffect).toMatch(/if\s*\(isActiveSpaceReady\s*&&\s*activeSpace\)/);
    expect(resetEffect.match(/setReloadToken\(/g)).toHaveLength(1);
    expect(resetEffect).toMatch(
      /\[isActiveSpaceReady,\s*activeSpace\?\.id,\s*initialFolderId\]/,
    );
  });

  it("does not directly reload on role or enabled changes", () => {
    const startIdx = src.indexOf("// Reload files when folder navigation");
    const endIdx = src.indexOf("// ─── Auto-polling", startIdx);
    const loaderEffect = src.slice(startIdx, endIdx);

    expect(loaderEffect).toMatch(/reloadToken\s*>\s*0\s*&&\s*isActiveSpaceReady/);
    const dependencies = loaderEffect.match(/\},\s*\[([^\]]+)\]\);/)?.[1] ?? "";
    expect(dependencies).toContain("reloadToken");
    expect(dependencies).not.toContain("activeSpace");
    expect(dependencies).not.toContain("enabled");
  });
});

describe("Knowledge retry status guards", () => {
  const utilsSrc = read("src/pages/knowledge/knowledgeUtils.ts");

  it("treats failed, timeout and violation files as retryable", () => {
    const startIdx = utilsSrc.indexOf("export function isKnowledgeItemRetryable");
    const endIdx = utilsSrc.indexOf("// ─── File upload constants", startIdx);
    const body = utilsSrc.slice(startIdx, endIdx);

    expect(body).toContain("FileStatus.FAILED");
    expect(body).toContain("FileStatus.TIMEOUT");
    expect(body).toContain("FileStatus.VIOLATION");
    expect(body).toMatch(/file\.hasFailedFiles\s*===\s*true/);
  });
});

describe("SpaceDetail UI — F027 infinite-scroll guards", () => {
  const src = read("src/pages/knowledge/SpaceDetail/index.tsx");
  const props = read("src/pages/knowledge/SpaceDetail/knowledgeSpaceTypes.ts");
  const presentation = read("src/pages/knowledge/SpaceDetail/KnowledgeSpacePresentation.tsx");

  it("no longer imports PaginationBar", () => {
    expect(src).not.toMatch(/import\s*\{[^}]*PaginationBar[^}]*\}\s*from\s*["']\.\/PaginationBar["']/);
  });

  it("declares the append callback on KnowledgeSpaceContentProps", () => {
    expect(props).toMatch(/onLoadMore:\s*\(\)\s*=>\s*void/);
  });

  it("declares hasMore prop on KnowledgeSpaceContentProps", () => {
    expect(props).toMatch(/hasMore:\s*boolean/);
  });

  it("renders the <LoadMore> sentinel through a shared bottom status", () => {
    expect(src).toMatch(/const\s+listBottomStatus[\s\S]{0,800}?<LoadMore/);
    expect(src).toMatch(/onLoad=\{onLoadMore\}/);
    expect(presentation).toMatch(/footer=\{listBottomStatus\}/);
  });

  it("LoadMore calls the KnowledgeSpaceContent onLoadMore prop", () => {
    expect(src).toMatch(/onLoad=\{onLoadMore\}/);
  });
});

describe("LoadMore component — F027 sentinel", () => {
  const src = read("src/pages/knowledge/SpaceDetail/LoadMore.tsx");

  it("uses IntersectionObserver rooted at nearest scrollable ancestor", () => {
    expect(src).toMatch(/findScrollableAncestor/);
    expect(src).toMatch(/new IntersectionObserver/);
    expect(src).toMatch(/overflowY\s*===\s*["']auto["']\s*\|\|\s*overflowY\s*===\s*["']scroll["']/);
  });

  it("keeps onLoad in a ref so observer always calls the latest closure", () => {
    expect(src).toMatch(/onLoadRef\.current\?\.\(\)/);
    expect(src).toMatch(/onLoadRef\.current\s*=\s*onLoad/);
  });

  it("disconnects observer on unmount", () => {
    expect(src).toMatch(/observer\.disconnect\(\)/);
  });
});
