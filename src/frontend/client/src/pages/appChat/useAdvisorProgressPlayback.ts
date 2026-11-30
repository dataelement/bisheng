import { useLayoutEffect, useRef, useState } from 'react';
import type { ProcessState } from '~/components/zhgyl/businessTimeline';
import useMediaQuery from '~/hooks/useMediaQuery';

// Match the original scene-progress-in animation. The clock controls visibility only.
const NODE_TRANSITION_MS = 480;

export function useAdvisorProgressPlayback(turnKey: string | undefined, frames: ProcessState[]) {
  const reducedMotion = useMediaQuery('(prefers-reduced-motion: reduce)');
  const [playhead, setPlayhead] = useState<{ key: string; index: number }>();
  const visibleSince = useRef(0);
  const index = playhead?.key === turnKey ? playhead?.index ?? 0 : 0;
  const lastIndex = frames.length - 1;
  const visibleIndex = reducedMotion ? lastIndex : Math.min(index, lastIndex);

  useLayoutEffect(() => {
    visibleSince.current = performance.now();
  }, [turnKey, visibleIndex]);

  useLayoutEffect(() => {
    if (!turnKey || index >= lastIndex) return;
    if (reducedMotion) {
      setPlayhead({ key: turnKey, index: lastIndex });
      return;
    }
    const timer = window.setTimeout(() => {
      setPlayhead({ key: turnKey, index: index + 1 });
    }, Math.max(0, NODE_TRANSITION_MS - (performance.now() - visibleSince.current)));
    return () => window.clearTimeout(timer);
  }, [turnKey, index, lastIndex, reducedMotion]);

  const state = frames[visibleIndex];
  return { state, settled: visibleIndex === lastIndex && Boolean(state?.finished) };
}
