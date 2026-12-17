import { PageLoadingContext, usePageLoading, usePageLoadingScope } from '@bisheng/ui/page-loading';
import type { ReactNode } from 'react';
import { LoadingIcon } from './index';
import { StartupLoading } from './StartupLoading';

export function PageLoadingBoundary({ children }: { children: ReactNode }) {
  const { register, busy, startup, label } = usePageLoadingScope(() =>
    document.getElementById('brand-startup-layer')?.hasAttribute('data-active') ?? false,
  );
  return (
    <PageLoadingContext.Provider value={register}>
      {children}
      {busy && (startup ? <StartupLoading /> : (
        <div role="status" aria-busy="true"
          className="bs-loading-delay pointer-events-none absolute inset-0 z-10 flex items-center justify-center">
          <div className="relative flex justify-center">
            <LoadingIcon className="size-20 text-primary" />
            {label && <span className="absolute top-full mt-3 whitespace-nowrap text-sm text-text-3">{label}</span>}
          </div>
        </div>
      ))}
    </PageLoadingContext.Provider>
  );
}

export function PageLoading({ label }: { label?: string }) {
  const delegated = usePageLoading(true, label);
  if (delegated) return null;
  return (
    <span className="bs-loading-delay inline-flex flex-col items-center gap-3">
      <LoadingIcon className="size-20 text-primary" />
      {label}
    </span>
  );
}
