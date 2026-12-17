import type { ReactNode } from "react";
import { PreviewLoadingProvider, type PreviewLoadingOptions } from "@bisheng/file-viewers/loading";
import { LoadingState } from "./LoadingState";

interface PlatformLoadingProviderProps {
  children: ReactNode;
}

const renderPreviewLoading = (options: PreviewLoadingOptions) => (
  <LoadingState {...options} className="h-full" />
);

export function PlatformLoadingProvider({ children }: PlatformLoadingProviderProps) {
  return <PreviewLoadingProvider renderLoading={renderPreviewLoading}>{children}</PreviewLoadingProvider>;
}
