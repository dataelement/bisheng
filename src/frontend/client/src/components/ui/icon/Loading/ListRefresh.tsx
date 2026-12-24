import Spinner from '~/components/svg/Spinner';
import { cn } from '~/utils';

/**
 * "The list is already on screen and we are pulling its first page again"
 * (组件-Loading加载.md §2.1 / §5): the cards stay, one 16px ring + 「正在加载…」
 * reports the wait. Callers own the placement: it must go in a slot that already
 * exists (the list's own status row, a toolbar) — given a row of its own it
 * pushed every card down and back up, and pinned absolutely it painted the ring
 * on top of the first row's cards.
 */
export function ListRefresh({ label, delay = true }: { label: string; delay?: boolean }) {
  return (
    <div
      role="status"
      className={cn(
        'pointer-events-none inline-flex items-center justify-center gap-2 whitespace-nowrap text-body text-text-3',
        // §5: a region that already has content waits 300ms before it says so;
        // the list's status row does not — it is only read once scrolled into view.
        delay && 'bs-loading-delay',
      )}
    >
      <Spinner size="16" className="motion-reduce:animate-none" />
      <span>{label}</span>
    </div>
  );
}
