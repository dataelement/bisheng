import { useSetRecoilState } from 'recoil';
import type { Artifact } from '~/common';
import FileIcon from '~/components/ui/icon/File';
import { useLocalize } from '~/hooks';
import store from '~/store';

const ArtifactButton = ({ artifact }: { artifact: Artifact | null }) => {
  const localize = useLocalize();
  const setVisible = useSetRecoilState(store.artifactsVisible);
  const setArtifactId = useSetRecoilState(store.currentArtifactId);
  if (artifact === null || artifact === undefined) {
    return null;
  }

  return (
    <div className="group relative my-4 rounded-xl text-sm text-text-primary">
      <button
        type="button"
        onClick={() => {
          setArtifactId(artifact.id);
          setVisible(true);
        }}
        className="relative overflow-hidden rounded-xl border border-border-medium transition-all duration-300 hover:border-border-xheavy hover:shadow-lg"
      >
        <div className="w-fit bg-surface-tertiary p-2 ">
          <div className="flex flex-row items-center gap-2">
            <FileIcon type="html" className="size-10 shrink-0" />
            <div className="overflow-hidden text-left">
              <div className="truncate font-medium">{artifact.title}</div>
              <div className="truncate text-text-secondary">
                {localize('com_ui_artifact_click')}
              </div>
            </div>
          </div>
        </div>
      </button>
      <br />
    </div>
  );
};

export default ArtifactButton;
