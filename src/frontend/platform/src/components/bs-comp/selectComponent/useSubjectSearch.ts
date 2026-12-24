import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ChangeEvent,
  type CompositionEvent,
  type ClipboardEvent,
} from "react";

export function normalizeSubjectKeyword(value: string): string {
  return value.replace(/\r\n|[\r\n]/g, " ").replace(/^\p{White_Space}+|\p{White_Space}+$/gu, "");
}

export function isSubjectKeywordTooLong(value: string): boolean {
  return Array.from(normalizeSubjectKeyword(value)).length > 255;
}

interface SearchPage<T> {
  data: T[];
  total: number;
  consumed?: number;
}
interface SearchOptions<T> {
  fetchPage: (keyword: string, page: number, signal: AbortSignal) => Promise<SearchPage<T>>;
  enabled?: boolean;
  emptyByDefault?: boolean;
  delay?: number;
  retainRowsOnAppend?: boolean;
  /** Keep the previous keyword's rows until the new ones arrive; compare `resultKeyword` before acting on them. */
  retainRowsOnSearch?: boolean;
  scopeKey?: string;
}

/** Keeps query identity separate from display text and invalidates immediately on edit. */
export function useSubjectSearch<T>({
  fetchPage,
  enabled = true,
  emptyByDefault = false,
  delay = 300,
  scopeKey = "",
  retainRowsOnAppend = false,
  retainRowsOnSearch = false,
}: SearchOptions<T>) {
  const [keyword, setKeyword] = useState("");
  const [rows, setRows] = useState<T[]>([]);
  const [total, setTotal] = useState(0);
  const [resultKeyword, setResultKeyword] = useState("");
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loadMoreFailed, setLoadMoreFailed] = useState(false);
  const [revision, setRevision] = useState(0);
  const composing = useRef(false);
  const request = useRef<AbortController | null>(null);
  const fetchRef = useRef(fetchPage);
  fetchRef.current = fetchPage;
  const current = useRef({ keyword: "", page: 1, loading: false, count: 0, total: 0 });
  const loadedScope = useRef(scopeKey);
  const scopeChanged = loadedScope.current !== scopeKey;
  if (scopeChanged) request.current?.abort();
  const normalized = normalizeSubjectKeyword(keyword);
  const tooLong = isSubjectKeywordTooLong(keyword);

  const load = useCallback(
    async (query: string, page: number, append: boolean) => {
      if (composing.current) return;
      request.current?.abort();
      const controller = new AbortController();
      request.current = controller;
      current.current.loading = true;
      setLoading(!append || !retainRowsOnAppend);
      setLoadingMore(append);
      setLoadMoreFailed(false);
      setFailed(false);
      try {
        const result = await fetchRef.current(query, page, controller.signal);
        if (controller.signal.aborted) return;
        const consumed = result.consumed ?? result.data.length;
        current.current = {
          keyword: query,
          page,
          loading: false,
          count: consumed === 0 ? result.total : append ? current.current.count + consumed : consumed,
          total: result.total,
        };
        setRows((prev) => (append ? [...prev, ...result.data] : result.data));
        setTotal(result.total);
        setResultKeyword(query);
      } catch {
        if (!controller.signal.aborted) {
          if (append && retainRowsOnAppend) setLoadMoreFailed(true);
          else {
            setFailed(true);
            if (retainRowsOnSearch) {
              setRows([]);
              setTotal(0);
              setResultKeyword("");
            }
          }
        }
      } finally {
        if (!controller.signal.aborted) {
          current.current.loading = false;
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [retainRowsOnAppend, retainRowsOnSearch],
  );

  const changeKeyword = useCallback(
    (value: string) => {
      request.current?.abort();
      current.current = {
        keyword: normalizeSubjectKeyword(value),
        page: 1,
        loading: true,
        count: 0,
        total: 0,
      };
      if (!retainRowsOnSearch) setRows([]);
      setLoadingMore(false);
      setLoadMoreFailed(false);
      setFailed(false);
      setKeyword(value);
      setRevision((v) => v + 1);
      setLoading(
        !composing.current &&
          !isSubjectKeywordTooLong(value) &&
          (!emptyByDefault || !!normalizeSubjectKeyword(value)),
      );
    },
    [emptyByDefault, retainRowsOnSearch],
  );

  useEffect(() => {
    request.current?.abort();
    // Rows from another scope may be out of bounds here, so only a keyword edit keeps them.
    const keepRows =
      retainRowsOnSearch && enabled && loadedScope.current === scopeKey && !!normalized && !tooLong;
    loadedScope.current = scopeKey;
    current.current = { keyword: normalized, page: 1, loading: true, count: 0, total: 0 };
    if (!keepRows) {
      setRows([]);
      setTotal(0);
      setResultKeyword("");
    }
    setLoadingMore(false);
    setLoadMoreFailed(false);
    setFailed(false);
    if (!enabled || composing.current || tooLong || (emptyByDefault && !normalized)) {
      setLoading(false);
      return;
    }
    setLoading(true);
    const timer = setTimeout(() => void load(normalized, 1, false), delay);
    return () => {
      clearTimeout(timer);
      request.current?.abort();
    };
  }, [enabled, normalized, revision, tooLong, emptyByDefault, delay, scopeKey, load, retainRowsOnSearch]);

  const loadMore = useCallback(() => {
    const state = current.current;
    if (
      !enabled ||
      failed ||
      loadMoreFailed ||
      scopeChanged ||
      composing.current ||
      tooLong ||
      state.loading ||
      state.count >= state.total
    )
      return;
    void load(state.keyword, state.page + 1, true);
  }, [enabled, failed, loadMoreFailed, scopeChanged, tooLong, load]);

  const retry = () => {
    if (!enabled || tooLong || composing.current) return;
    const state = current.current;
    const append = state.keyword === normalized && state.count > 0;
    void load(normalized, append ? state.page + 1 : 1, append);
  };

  return {
    loadingMore,
    loadMoreFailed,
    keyword,
    normalized,
    tooLong,
    rows: scopeChanged ? [] : rows,
    total: scopeChanged ? 0 : total,
    resultKeyword: scopeChanged ? "" : resultKeyword,
    loading: (enabled && scopeChanged) || loading,
    failed: !scopeChanged && failed,
    changeKeyword,
    loadMore,
    retry,
    inputProps: {
      value: keyword,
      onChange: (event: ChangeEvent<HTMLInputElement>) => changeKeyword(event.target.value),
      onCompositionStart: () => {
        composing.current = true;
        request.current?.abort();
        if (!retainRowsOnSearch) setRows([]);
        setLoading(false);
        setRevision((value) => value + 1);
      },
      onCompositionEnd: (event: CompositionEvent<HTMLInputElement>) => {
        composing.current = false;
        changeKeyword(event.currentTarget.value);
      },
      onPaste: (event: ClipboardEvent<HTMLInputElement>) => {
        const pasted = event.clipboardData.getData("text");
        if (!/[\r\n]/.test(pasted)) return;
        event.preventDefault();
        const input = event.currentTarget;
        changeKeyword(
          input.value.slice(0, input.selectionStart ?? 0) +
            pasted.replace(/\r\n|[\r\n]/g, " ") +
            input.value.slice(input.selectionEnd ?? input.value.length),
        );
      },
    },
  };
}
