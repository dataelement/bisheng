import { useCallback, useMemo, memo } from 'react';
import throttle from 'lodash/throttle';
import { ResizableHandleAlt, ResizablePanel, ResizablePanelGroup } from '~/components/ui/Resizable';
import { normalizeLayout } from '~/utils';

interface SidePanelProps {
  defaultLayout?: number[] | undefined;
  artifacts?: React.ReactNode;
  children: React.ReactNode;
}

const SidePanelGroup = ({ defaultLayout = [97, 3], artifacts, children }: SidePanelProps) => {
  const calculateLayout = useCallback(() => {
    if (artifacts == null) {
      const navSize = defaultLayout.length === 2 ? defaultLayout[1] : defaultLayout[2];
      return [100 - navSize, navSize];
    } else {
      const navSize = 0;
      const remainingSpace = 100 - navSize;
      const newMainSize = Math.floor(remainingSpace / 2);
      const artifactsSize = remainingSpace - newMainSize;
      return [newMainSize, artifactsSize, navSize];
    }
  }, [artifacts, defaultLayout]);

  const currentLayout = useMemo(() => normalizeLayout(calculateLayout()), [calculateLayout]);

  const throttledSaveLayout = useCallback(
    throttle((sizes: number[]) => {
      const normalizedSizes = normalizeLayout(sizes);
      localStorage.setItem('react-resizable-panels:layout', JSON.stringify(normalizedSizes));
    }, 350),
    [],
  );

  const minSizeMain = useMemo(() => (artifacts != null ? 15 : 30), [artifacts]);

  return (
    <ResizablePanelGroup
      direction="horizontal"
      onLayout={(sizes) => throttledSaveLayout(sizes)}
      className="transition-width relative h-full w-full flex-1 overflow-auto bg-presentation"
    >
      <ResizablePanel
        defaultSize={currentLayout[0]}
        minSize={minSizeMain}
        order={1}
        id="messages-view"
      >
        {children}
      </ResizablePanel>
      {artifacts != null && (
        <>
          <ResizableHandleAlt withHandle className="ml-3 bg-border-medium text-text-primary" />
          <ResizablePanel
            defaultSize={currentLayout[1]}
            minSize={minSizeMain}
            order={2}
            id="artifacts-panel"
          >
            {artifacts}
          </ResizablePanel>
        </>
      )}
    </ResizablePanelGroup>
  );
};

export default memo(SidePanelGroup);
