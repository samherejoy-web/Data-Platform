import AxeBuilder from '@axe-core/playwright';
import { type Locator, type Page, expect } from '@playwright/test';

export const FORBIDDEN = /verif(y|ied|ies|ication)|boxyhq/i;

export const seriousIssues = async (page: Page) => {
  const { violations } = await new AxeBuilder({ page }).analyze();
  return violations
    .filter(({ impact }) => impact === 'serious' || impact === 'critical')
    .map(({ id, nodes }) => `${id}: ${nodes.map((n) => n.html).join(' | ')}`);
};

const sidewaysScroll = (page: Page) =>
  page.evaluate(() => {
    const root = document.documentElement;
    return root.scrollWidth - root.clientWidth;
  });

/** Everything that a person can see or hear: text, title, and the texts in attributes. */
export const textsOf = (page: Page) =>
  page.evaluate(() => {
    const body = document.body.cloneNode(true) as HTMLElement;
    body.querySelectorAll('script, style').forEach((node) => node.remove());
    const names = ['alt', 'title', 'aria-label', 'placeholder'];
    const attributes = Array.from(body.querySelectorAll('*')).flatMap((node) =>
      names.map((name) => node.getAttribute(name) ?? '')
    );
    return [document.title, body.textContent, ...attributes].join('\n');
  });

/** Collects each block by the content security policy. Call it before the first page. */
export const watchPolicy = (page: Page) => {
  const blocked: string[] = [];
  page.on('console', (message) => {
    if (/content security policy/i.test(message.text()))
      blocked.push(message.text());
  });
  return blocked;
};

const picture = async (page: Page, name: string, width: number) => {
  const folder = process.env.E2E_SCREENS;
  if (folder)
    await page.screenshot({
      path: `${folder}/${name}-${width}.png`,
      fullPage: true,
    });
};

/** The checks for each page: axe, no sideways scroll on a phone, and no forbidden word. */
export const checkPage = async (page: Page, name: string) => {
  await expect(page.getByRole('main')).toBeVisible();
  await expect(page.getByText('Loading…')).toHaveCount(0);
  await page.evaluate(() => document.fonts.ready);
  for (const width of [1440, 390, 360]) {
    await page.setViewportSize({ width, height: width === 1440 ? 900 : 780 });
    expect(await sidewaysScroll(page), `${name} at ${width} px`).toBe(0);
    if (width !== 360) await picture(page, name, width);
    if (width !== 390)
      expect(await seriousIssues(page), `${name} at ${width} px`).toEqual([]);
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  expect(await textsOf(page), name).not.toMatch(FORBIDDEN);
};

/** Goes to a control with only the Tab key. */
export const tabTo = async (page: Page, target: Locator, key = 'Tab') => {
  for (let i = 0; i < 60; i++) {
    await page.keyboard.press(key);
    if (await target.evaluate((node) => node === document.activeElement))
      return;
  }
  throw new Error(`The keyboard does not get to ${target}`);
};
