import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { ToolUsageSelect, toolUsageOf } from './ToolUsageSelect';

afterEach(() => cleanup());

it('maps the two stored flags onto one usage', () => {
  expect(toolUsageOf({})).toBe('optional');
  expect(toolUsageOf({ default_checked: true })).toBe('default');
  expect(toolUsageOf({ default_checked: 1, auto_enabled: 0 })).toBe('default');
  expect(toolUsageOf({ default_checked: true, auto_enabled: true })).toBe('auto');
});

it('offers three options with a description each and reports the new one', async () => {
  const onChange = vi.fn();
  render(<ToolUsageSelect value="default" toolName="Web search" onChange={onChange} />);

  const select = screen.getByRole('combobox', { name: 'capabilityUsage.ariaLabel' });
  expect(select).toHaveTextContent('capabilityUsage.default');
  fireEvent.click(select);
  expect(await screen.findAllByRole('option')).toHaveLength(3);
  expect(screen.getByText('capabilityUsage.autoDesc')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('option', { name: /capabilityUsage\.auto/ }));

  expect(onChange).toHaveBeenCalledWith('auto');
});

it('keeps a read-only control focusable but closed', () => {
  const onChange = vi.fn();
  render(<ToolUsageSelect value="optional" toolName="Web search" onChange={onChange} readOnly reason="why" />);

  const select = screen.getByRole('combobox', { name: 'capabilityUsage.ariaLabel' });
  expect(select).toHaveAttribute('aria-readonly', 'true');
  expect(select).toHaveAttribute('tabindex', '0');
  fireEvent.click(select);
  expect(screen.queryByRole('option')).toBeNull();
  expect(onChange).not.toHaveBeenCalled();
});

it('disables the control on request', () => {
  render(<ToolUsageSelect value="auto" toolName="PDF" onChange={vi.fn()} disabled />);
  expect(screen.getByRole('combobox', { name: 'capabilityUsage.ariaLabel' })).toHaveAttribute('aria-disabled', 'true');
});
