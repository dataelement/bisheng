import { fireEvent, render } from '@testing-library/react';
import { LoadingIcon } from './index';

jest.mock('~/utils', () => ({ cn: (...classes: string[]) => classes.filter(Boolean).join(' ') }));

const originalBrand = window.BRAND_CONFIG;
afterEach(() => { window.BRAND_CONFIG = originalBrand; });

it('honors custom artwork and extra animation, then falls back on image failure', () => {
  const url = 'https://example.org/assets/bisheng/loading.svg';
  window.BRAND_CONFIG = { loading: { icon: { url }, animation: 'animate-bounce' } };
  const { container, rerender } = render(<LoadingIcon />);
  const image = container.querySelector('img')!;
  expect(image.src).toBe(url);
  expect(image.classList.contains('animate-bounce')).toBe(true);
  fireEvent.error(image);
  expect(container.querySelector('.bs-tick-spinner')).not.toBeNull();
  window.BRAND_CONFIG = { URLLoadingIcon: 'https://example.org/brand.gif?v=2', loadingAnimation: 'animate-spin' };
  rerender(<LoadingIcon />);
  expect(container.querySelector('img')!.classList.contains('animate-spin')).toBe(false);
});
