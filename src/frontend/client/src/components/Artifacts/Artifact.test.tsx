import { act, render } from '@testing-library/react';
import { Artifact } from './Artifact';

let mockArtifacts: Record<string, unknown> | null = null;
const mockSetArtifacts = (update: (prev: typeof mockArtifacts) => typeof mockArtifacts) => {
  mockArtifacts = update(mockArtifacts);
};

jest.mock('recoil', () => ({ useSetRecoilState: () => mockSetArtifacts }));
jest.mock('~/store/artifacts', () => ({ artifactsState: {} }));
jest.mock('~/Providers', () => ({
  useMessageContext: () => ({ messageId: 'm1' }),
  useArtifactContext: () => ({ getNextIndex: () => 0, resetCounter: () => undefined }),
}));
jest.mock('~/utils', () => ({
  logger: { log: () => undefined },
  extractContent: (children: unknown) => String(children),
}));
jest.mock('./ArtifactButton', () => ({ __esModule: true, default: () => null }));

it('drops its artifact from the panel when the message leaves the screen', () => {
  const props = { identifier: 't1', type: 'text/html', title: 'Demo', node: null } as object as React.ComponentProps<typeof Artifact>;
  const { unmount } = render(<Artifact {...props}>{'<h1>hi</h1>'}</Artifact>);
  expect(Object.keys(mockArtifacts ?? {})).toHaveLength(1);
  act(() => unmount());
  expect(Object.keys(mockArtifacts ?? {})).toHaveLength(0);
});
