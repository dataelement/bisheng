import Spinner from '~/components/svg/Spinner';

/**
 * "The list is already on screen and we are pulling its first page again"
 * (组件-Loading加载.md §2.1 / §5): the cards stay, one 16px ring + 「正在加载…」
 * reports the wait. Deliberately not a row inside the list: taking height there
 * pushed the cards down and back up on every refresh (a jump), and an absolute
 * overlay painted the ring on top of the first row's cards. Callers put it in a
 * fixed-height toolbar slot instead, where it shifts nothing.
 */
export function ListRefresh({ label }: { label: string }) {
  return (
    <div
      role="status"
      className="bs-loading-delay pointer-events-none inline-flex items-center justify-center gap-2 whitespace-nowrap text-body text-text-3"
    >
      <Spinner size="16" className="motion-reduce:animate-none" />
      <span>{label}</span>
    </div>
  );
}
