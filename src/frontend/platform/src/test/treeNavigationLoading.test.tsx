import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  TreeNavigation, TreeNavigationList, TreeNavigationLoadingScope, TreeNavigationNode,
} from '@bisheng/ui';

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

function advance(ms: number) {
  act(() => { vi.advanceTimersByTime(ms); });
}

function tree(stage: 'root' | 'branch' | 'collapsed' | 'refresh', initial = true) {
  return (
    <TreeNavigation aria-label="Departments">
      <TreeNavigationLoadingScope label="Loading nodes" initialLoading={initial}>
        <TreeNavigationList loading={stage === 'root'} expandedRoot>
          {stage !== 'root' && (
            <TreeNavigationNode name="Design" icon={null} loading
              disclosure={{ expanded: stage !== 'collapsed', onToggle: vi.fn(), label: 'Toggle' }}>
              {stage === 'refresh' && <TreeNavigationNode name="UX" depth={1} icon={null} />}
            </TreeNavigationNode>
          )}
        </TreeNavigationList>
      </TreeNavigationLoadingScope>
    </TreeNavigation>
  );
}

it('shares the initial deadline across automatic expansion and keeps existing rows during refresh', () => {
  const view = render(tree('root'));
  advance(220);
  view.rerender(tree('branch'));
  advance(79);
  expect(screen.queryByRole('status')).toBeNull();
  advance(1);
  const status = screen.getByRole('status', { name: 'Loading nodes' });
  expect(status.closest('[data-tree-node]')).not.toBeNull();
  expect(status.querySelectorAll('[data-slot="skeleton"]')).toHaveLength(6);
  view.rerender(tree('branch', false));
  expect(screen.getByRole('status')).toBe(status);
  view.rerender(tree('refresh', false));
  advance(400);
  expect(screen.queryByRole('status')).toBeNull();
  expect(screen.getByRole('button', { name: 'UX' })).toBeVisible();
});

it('cancels short waits and starts a fresh delay only for a newly opened branch', () => {
  const view = render(tree('root', false));
  advance(120);
  view.rerender(tree('collapsed', false));
  advance(350);
  expect(screen.queryByRole('status')).toBeNull();
  view.rerender(tree('branch', false));
  advance(299);
  expect(screen.queryByRole('status')).toBeNull();
  advance(1);
  expect(screen.getByRole('status')).toBeInTheDocument();
  view.rerender(tree('collapsed', false));
  expect(screen.queryByRole('status')).toBeNull();
});
