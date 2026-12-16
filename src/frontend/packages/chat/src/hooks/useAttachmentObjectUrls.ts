import { useCallback, useEffect, useRef } from 'react';
import type { ChatAttachment } from '../core/types';

type Entry = { version: string; controller: AbortController; promise: Promise<string>; url?: string };

/** Host-authorized bytes only; never let a viewer bypass the host's request scope. */
export function useAttachmentObjectUrls(load: (file: ChatAttachment, signal: AbortSignal) => Promise<Blob>) {
  const loader = useRef(load);
  loader.current = load;
  const entries = useRef(new Map<string, Entry>());
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    const cache = entries.current;
    return () => {
      mounted.current = false;
      for (const entry of cache.values()) {
        entry.controller.abort();
        if (entry.url) URL.revokeObjectURL(entry.url);
      }
      cache.clear();
    };
  }, []);
  return useCallback((file: ChatAttachment) => {
    if (!mounted.current) return Promise.reject(new DOMException('Aborted', 'AbortError'));
    const key = file.id || file.url;
    const version = JSON.stringify([file.url, file.contentHash]);
    const previous = entries.current.get(key);
    if (previous?.version === version) return previous.promise;
    previous?.controller.abort();
    if (previous?.url) URL.revokeObjectURL(previous.url);
    const controller = new AbortController();
    const entry: Entry = { version, controller, promise: Promise.resolve('') };
    entries.current.set(key, entry);
    entry.promise = Promise.resolve().then(() => loader.current(file, controller.signal)).then(blob => {
      if (controller.signal.aborted) throw new DOMException('Aborted', 'AbortError');
      entry.url = URL.createObjectURL(blob);
      return entry.url;
    }).catch(error => {
      if (entries.current.get(key) === entry) entries.current.delete(key);
      if (controller.signal.aborted) throw new DOMException('Aborted', 'AbortError');
      throw error;
    });
    return entry.promise;
  }, []);
}
