/** @jest-environment node */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

/**
 * The green accent is declared twice: once in style.css for the running app and
 * once inline in index.html for the startup spinner, which paints before the
 * bundle's stylesheet exists. If the two drift, every refresh flashes the blue
 * default first. This test is the only thing keeping them equal.
 */
const GREEN_PRIMARY = /\.theme-green\s*\{[^}]*?--primary:\s*([^;]+);/;

function greenPrimary(file: string) {
  return readFileSync(resolve(__dirname, '../..', file), 'utf8').match(GREEN_PRIMARY)?.[1]?.trim();
}

it('declares the startup spinner green accent inline, matching style.css', () => {
  expect(greenPrimary('index.html')).toBe(greenPrimary('src/style.css'));
});
