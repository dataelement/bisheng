import { createContext, useCallback, useContext, useLayoutEffect, useRef, useState } from 'react';

type Register = (label?: string) => () => void;
export const PageLoadingContext = createContext<Register | null>(null);

/** Only whole-page placeholders opt in. Panels, controls and skeletons stay local. */
export function usePageLoading(active = true, label?: string) {
  const register = useContext(PageLoadingContext);
  useLayoutEffect(() => {
    if (active && register) return register(label);
  }, [active, register, label]);
  return active && register !== null;
}

/** Suspense and data placeholders can unmount and mount in the same commit.
 * Layout effects are batched before paint, so the indicator stays mounted. */
export function usePageLoadingScope(initialStartup: () => boolean) {
  const parent = useContext(PageLoadingContext);
  const [startup, setStartup] = useState(initialStartup);
  const [busy, setBusy] = useState(false);
  const [label, setLabel] = useState<string>();
  const pending = useRef(0);
  const register = useCallback((text?: string) => {
    if (!pending.current) setLabel(text);
    pending.current += 1;
    setBusy(true);
    return () => {
      pending.current -= 1;
      if (pending.current === 0) setBusy(false);
    };
  }, []);

  useLayoutEffect(() => {
    if (pending.current === 0) setStartup(false);
  }, [busy]);

  return { register: parent ?? register, busy, startup, label };
}

const owners = new WeakMap<HTMLElement, number>();

/** Keep the boot artwork active across cleanup/mount and synchronous layout
 * reads. The microtask runs before paint and never gates application data. */
export function useStartupLayer(layer: HTMLElement | null) {
  useLayoutEffect(() => {
    if (!layer) return;
    owners.set(layer, (owners.get(layer) ?? 0) + 1);
    layer.setAttribute('data-active', '');
    return () => {
      const count = (owners.get(layer) ?? 1) - 1;
      owners.set(layer, count);
      if (count === 0) queueMicrotask(() => {
        if (!owners.get(layer)) layer.removeAttribute('data-active');
      });
    };
  }, [layer]);
}
