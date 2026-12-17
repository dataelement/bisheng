import type { PreviewLoadingOptions } from '@bisheng/file-viewers/loading';
import Spinner from '~/components/svg/Spinner';
import { LoadingIcon } from './index';

export function renderPreviewLoading({ size, label }: PreviewLoadingOptions) {
  return (
    <div role="status" aria-label={label} aria-busy="true" className={size === "inline" ? "inline-flex" : "bs-loading-delay flex h-full items-center justify-center"}>
      {size === 'inline' ? <Spinner /> : <LoadingIcon className={size === 'page' ? 'size-20' : 'size-10'} />}
    </div>
  );
}
