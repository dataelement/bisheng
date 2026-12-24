import { createContext, useCallback, useContext, useLayoutEffect, useRef, useState } from 'react';

type Register = (label?: string) => () => void;
export const PageLoadingContext = createContext<Register | null>(null);

// Keep the route start through the commit that swaps Suspense for the data view.
const pageStarts = new WeakMap<Register, number>();

/** Delay only the placeholder, crediting any time already spent on the route. */
export function useSkeletonVisible(pending: boolean, local = false, inherited?: boolean) {
  const register = useContext(PageLoadingContext);
  const [visible, setVisible] = useState(pending && inherited === true);

  useLayoutEffect(() => {
    // A branch can outlive the shared initial load. Keep its last visibility
    // when another branch starts a separate wait.
    if (!pending || inherited !== undefined) {
      setVisible(pending && inherited === true);
      return;
    }
    const now = performance.now();
    const start = !local && register ? pageStarts.get(register) : undefined;
    const remaining = 300 - (now - (start ?? now));
    // A visible route indicator owns this whole wait. Re-register in the
    // same layout phase so swapping out Suspense cannot restart its animation.
    const startup = !local && register && document.getElementById('brand-startup-layer');
    const startupVisible = startup && startup.hasAttribute('data-active') && getComputedStyle(startup).opacity === '1';
    if (register && (remaining <= 0 || startupVisible)) {
      setVisible(false);
      return register();
    }
    const timer = window.setTimeout(() => setVisible(true), remaining);
    return () => window.clearTimeout(timer);
  }, [pending, register, local, inherited]);

  return pending && visible;
}

/** Only whole-page placeholders opt in. Panels and controls stay local. */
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
    if (pending.current === 0) {
      pageStarts.delete(register);
      setStartup(false);
    } else if (!pageStarts.has(register)) {
      pageStarts.set(register, performance.now());
    }
  }, [busy, register]);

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
