import { useLayoutEffect, useState, type RefObject } from 'react';

/** Measure the composer alignment and its top edge relative to the trigger. */
export function useComposerMenuAnchor(trigger: RefObject<HTMLButtonElement>, open: boolean) {
  const [anchor, setAnchor] = useState({ width: 248, composerTopOffset: 0, alignOffset: 0 });
  useLayoutEffect(() => {
    if (!open) return;
    const button = trigger.current;
    const composer = button?.closest('.dsh-chat-composer');
    if (!button || !composer) return;
    const measure = () => {
      const bounds = composer.getBoundingClientRect();
      const control = button.getBoundingClientRect();
      setAnchor({
        width: bounds.width,
        composerTopOffset: control.top - bounds.top,
        alignOffset: bounds.left - control.left,
      });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(composer);
    window.addEventListener('resize', measure);
    window.addEventListener('scroll', measure, true);
    return () => {
      observer.disconnect();
      window.removeEventListener('resize', measure);
      window.removeEventListener('scroll', measure, true);
    };
  }, [open, trigger]);
  return anchor;
}
