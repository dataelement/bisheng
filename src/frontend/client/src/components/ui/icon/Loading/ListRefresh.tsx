import Spinner from '~/components/svg/Spinner';

export function ListRefresh({ label }: { label: string }) {
  return (
    <div role="status" aria-label={label}
      className="bs-loading-delay pointer-events-none absolute inset-x-0 top-0 z-10 flex justify-center text-text-3">
      <Spinner size="16" className="motion-reduce:animate-none" />
    </div>
  );
}
