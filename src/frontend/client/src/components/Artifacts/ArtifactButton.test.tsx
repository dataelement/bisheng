import { render, screen } from '@testing-library/react';
import type { Artifact } from '~/common';
import ArtifactButton from './ArtifactButton';

jest.mock('recoil', () => ({ useSetRecoilState: () => jest.fn() }));
jest.mock('~/hooks', () => ({ useLocalize: () => (key: string) => key }));
jest.mock('~/store', () => ({ __esModule: true, default: {} }));

it('renders an artifact that has no uploaded file behind it', () => {
  render(<ArtifactButton artifact={{ id: 'a1', title: 'Demo page', lastUpdateTime: 0 } as Artifact} />);
  expect(screen.getByRole('button')).toHaveTextContent('Demo page');
});
