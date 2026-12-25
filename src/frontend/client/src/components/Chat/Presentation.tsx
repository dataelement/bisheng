import { useRecoilValue } from 'recoil';
import { lazy, Suspense, useMemo } from 'react';
import { SidePanelGroup } from '~/components/SidePanel';
import { EditorProvider } from '~/Providers';
import store from '~/store';

// Artifacts pulls in Sandpack + CodeMirror (~600 KB); load it only when an artifact is shown.
const Artifacts = lazy(() => import('~/components/Artifacts/Artifacts'));

export default function Presentation({ children }: { children: React.ReactNode }) {
  const artifacts = useRecoilValue(store.artifactsState);
  const artifactsVisible = useRecoilValue(store.artifactsVisible);

  const defaultLayout = useMemo(() => {
    const resizableLayout = localStorage.getItem('react-resizable-panels:layout');
    return typeof resizableLayout === 'string' ? JSON.parse(resizableLayout) : undefined;
  }, []);
  return (
    // Drag-and-drop is handled by AiChatInput's window-level `useFileDropAndPaste`
    // (isLinsight-aware, with its own overlay). A second react-dnd DragDropWrapper
    // here double-handled every drop — both fired for one drop, racing two uploads
    // and surfacing a spurious "file validation" toast — so it was removed.
    <div className="relative flex w-full grow overflow-hidden bg-presentation">
      <SidePanelGroup
        defaultLayout={defaultLayout}
        artifacts={
          artifactsVisible === true && Object.keys(artifacts ?? {}).length > 0 ? (
            <EditorProvider>
              <Suspense fallback={null}>
                <Artifacts />
              </Suspense>
            </EditorProvider>
          ) : null
        }
      >
        <main className="flex h-full min-h-0 flex-col overflow-hidden" role="main">
          {children}
        </main>
      </SidePanelGroup>
    </div>
  );
}
