import AxeBuilder from '@axe-core/playwright';
import { type Page, expect, test } from '@playwright/test';
import { encode } from 'next-auth/jwt';
import { contrast } from '../../components/shell/BrandProvider';

const shells = ['/design-preview', '/design-preview?shell=admin'];
const brands = [...shells, '/design-preview?brand=dark'];
const desktop = { width: 1440, height: 900 };
const phone = { width: 390, height: 844 };

test.beforeEach(async ({ context }) => {
  const value = await encode({
    token: { sub: 'preview', name: 'Preview' },
    secret: process.env.DESIGN_AUTH_SECRET as string,
  });
  // A cookie is for all ports of a host.
  await context.addCookies([
    { name: 'next-auth.session-token', value, domain: 'localhost', path: '/' },
  ]);
});

const problems = async (page: Page) => {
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

const button = (page: Page, name: string) =>
  page.getByRole('button', { name, exact: true });

for (const path of brands) {
  for (const size of [desktop, phone]) {
    test(`axe finds no serious issue: ${path} at ${size.width} px`, async ({
      page,
    }) => {
      await page.setViewportSize(size);
      await page.goto(path);
      expect(await problems(page)).toEqual([]);
    });
  }
}

for (const path of shells) {
  test(`no sideways scroll at 360 px: ${path}`, async ({ page }) => {
    await page.setViewportSize({ width: 360, height: 740 });
    await page.goto(path);
    expect(await sidewaysScroll(page)).toBe(0);
    const name = page.getByRole('banner').getByText('ProofLead');
    expect(await name.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(
      0
    );
    await button(page, 'Delete the list').click();
    await expect(page.getByRole('alertdialog')).toBeInViewport({ ratio: 1 });
    expect(await sidewaysScroll(page)).toBe(0);
  });
}

test('axe finds no serious issue in the open layers', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/design-preview');
  await button(page, 'Row actions').click();
  await expect(page.getByRole('menu')).toBeVisible();
  expect(await problems(page)).toEqual([]);
  await page.keyboard.press('Escape');

  await button(page, 'Rename the list').click();
  await expect(page.getByRole('dialog')).toBeVisible();
  expect(await problems(page)).toEqual([]);
  await page.keyboard.press('Escape');

  await button(page, 'Delete the list').click();
  await page
    .getByRole('alertdialog')
    .getByText('Delete', { exact: true })
    .click();
  expect(await problems(page)).toEqual([]);
  await page.keyboard.press('Escape');

  await button(page, 'Show an error').click();
  await button(page, 'What is a credit?').focus();
  await expect(page.getByRole('tooltip')).toBeVisible();
  expect(await problems(page)).toEqual([]);
});

test('the keyboard operates a dialog', async ({ page }) => {
  await page.goto('/design-preview');
  const opener = button(page, 'Rename the list');
  await opener.focus();
  await page.keyboard.press('Enter');
  const dialog = page.getByRole('dialog', { name: 'Rename the list' });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByLabel('List name')).toBeFocused();
  for (let i = 0; i < 8; i++) {
    await page.keyboard.press('Tab');
    expect(
      await dialog.evaluate((el) => el.contains(document.activeElement))
    ).toBe(true);
  }
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(opener).toBeFocused();
});

test('the confirm dialog needs a reason', async ({ page }) => {
  await page.goto('/design-preview');
  await button(page, 'Delete the list').click();
  const dialog = page.getByRole('alertdialog', { name: 'Delete the list?' });
  const reason = dialog.getByLabel('Reason');
  const confirm = dialog.getByRole('button', { name: 'Delete', exact: true });
  await reason.fill('  no  ');
  await confirm.click();
  await expect(dialog).toBeVisible();
  await expect(reason).toBeFocused();
  await expect(reason).toHaveAttribute('aria-invalid', 'true');
  await expect(reason).toHaveAccessibleDescription(/Give a reason/);

  // The first try fails on purpose. The dialog stays open and keeps the text.
  await reason.fill('This must fail.');
  await confirm.click();
  await expect(dialog.getByRole('alert')).toContainText('did not work');
  await expect(reason).toHaveValue('This must fail.');

  await reason.fill(' The list is a copy. ');
  await confirm.click();
  await expect(dialog).toBeHidden();
  await expect(
    page.getByText('Deleted. Reason: The list is a copy.', { exact: true })
  ).toBeVisible();

  await button(page, 'Delete the list').click();
  await expect(reason).toHaveValue('');
});

test('two clicks at the same time start one action', async ({ page }) => {
  await page.goto('/design-preview');
  await button(page, 'Delete the list').click();
  const dialog = page.getByRole('alertdialog');
  await dialog.getByLabel('Reason').fill('Two clicks.');
  await dialog
    .getByRole('button', { name: 'Delete', exact: true })
    .evaluate((el: HTMLElement) => {
      el.click();
      el.click();
    });
  await expect(dialog).toBeHidden();
  await expect(page.getByText('Deleted. Reason: Two clicks.')).toHaveCount(1);
});

test('a busy dialog waits for the result', async ({ page }) => {
  await page.goto('/design-preview');
  await button(page, 'Delete the list').click();
  const dialog = page.getByRole('alertdialog');
  await dialog.getByLabel('Reason').fill('This must wait.');
  const confirm = dialog.getByRole('button', { name: 'Delete', exact: true });
  await confirm.click();
  await expect(confirm).toHaveAttribute('aria-busy', 'true');
  await expect(dialog.getByRole('button', { name: 'Cancel' })).toBeDisabled();
  await page.keyboard.press('Escape');
  // A normal click waits for aria-disabled, so this sends the event directly.
  await confirm.dispatchEvent('click');
  await expect(dialog).toBeVisible();
  await expect(dialog).toBeHidden();
  await expect(page.getByText('Deleted. Reason: This must wait.')).toHaveCount(
    1
  );
});

test('a click on a message does not close a dialog', async ({ page }) => {
  await page.goto('/design-preview');
  await button(page, 'Show an error').click();
  await button(page, 'Rename the list').click();
  const dialog = page.getByRole('dialog', { name: 'Rename the list' });
  await dialog.getByLabel('List name').fill('A new name');
  const message = page.getByText('The list is not saved. Try again.');
  await message.click();
  await expect(dialog.getByLabel('List name')).toHaveValue('A new name');
  await page.getByLabel('Close message').click();
  await expect(message).toBeHidden();
  await expect(dialog).toBeVisible();
  // A click on the page behind the dialog closes it.
  await page.mouse.click(5, 400);
  await expect(dialog).toBeHidden();
});

test('the focus goes to the content if the opener is gone', async ({
  page,
}) => {
  await page.goto('/design-preview');
  await button(page, 'Delete the draft').click();
  const dialog = page.getByRole('alertdialog');
  await dialog.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(dialog).toBeHidden();
  await expect(button(page, 'Delete the draft')).toHaveCount(0);
  await expect(page.getByRole('main')).toBeFocused();
});

for (const brand of ['northline', 'dark', 'red']) {
  test(`the primary button is easy to see and read: ${brand}`, async ({
    page,
  }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.goto(`/design-preview?brand=${brand}`);
    const primary = button(page, 'Primary');
    const look = async () => {
      const style = await primary.evaluate((el) => {
        const { color, backgroundColor, borderColor, filter } =
          getComputedStyle(el);
        return { color, backgroundColor, borderColor, filter };
      });
      const hex = (rgb: string) =>
        `#${(rgb.match(/\d+/g) ?? [])
          .map((part) => Number(part).toString(16).padStart(2, '0'))
          .join('')}`;
      // A filter changes the colours after this calculation.
      expect(style.filter).toBe('none');
      expect(
        contrast(hex(style.color), hex(style.backgroundColor))
      ).toBeGreaterThanOrEqual(4.5);
      for (const surface of ['#181311', '#201a17', '#2b2320'])
        expect(
          contrast(hex(style.borderColor), surface)
        ).toBeGreaterThanOrEqual(3);
      return style.backgroundColor;
    };
    const normal = await look();
    await primary.hover();
    expect(await look()).not.toBe(normal);
  });
}

test('the old pages keep the colours of daisyui', async ({ page }) => {
  const token = () =>
    page.evaluate(() =>
      getComputedStyle(document.documentElement).getPropertyValue('--ac')
    );
  await page.goto('/auth/login');
  expect(await token()).not.toContain('#');
  await page.goto('/design-preview');
  expect(await token()).not.toContain('#');
  expect(
    await page.evaluate(
      () => getComputedStyle(document.documentElement).backgroundColor
    )
  ).toBe('rgb(24, 19, 17)');
});

test('the keyboard operates a menu', async ({ page }) => {
  await page.goto('/design-preview');
  const opener = button(page, 'Row actions');
  await opener.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('menuitem', { name: 'Open' })).toBeFocused();
  await page.keyboard.press('ArrowDown');
  await expect(page.getByRole('menuitem', { name: 'Export' })).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('menu')).toBeHidden();
  await expect(opener).toBeFocused();
  await expect(page.getByText('Export started')).toBeVisible();
  await page.keyboard.press('Enter');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('menu')).toBeHidden();
  await expect(opener).toBeFocused();
});

test('the focus returns to the menu button after a dialog', async ({
  page,
}) => {
  await page.goto('/design-preview');
  const opener = button(page, 'Row actions');
  await opener.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('menuitem', { name: 'Open' })).toBeFocused();
  await page.keyboard.press('End');
  await expect(
    page.getByRole('menuitem', { name: 'Delete all rows' })
  ).toBeFocused();
  await page.keyboard.press('Enter');
  const dialog = page.getByRole('alertdialog');
  await expect(dialog.getByLabel('Reason')).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(dialog).toBeHidden();
  await expect(opener).toBeFocused();
});

test('the keyboard operates tabs', async ({ page }) => {
  await page.goto('/design-preview');
  await page.getByRole('tab', { name: 'People' }).focus();
  await page.keyboard.press('ArrowRight');
  const companies = page.getByRole('tab', { name: 'Companies' });
  await expect(companies).toBeFocused();
  await expect(companies).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('tabpanel')).toContainText('160 companies');
});

test('the keyboard sorts a table', async ({ page }) => {
  await page.goto('/design-preview');
  const table = page.getByRole('table', { name: 'People', exact: true });
  const header = table.getByRole('columnheader', { name: 'Employees' });
  const first = table.getByRole('row').nth(1);
  await expect(header).toHaveAttribute('aria-sort', 'none');
  await header.getByRole('button').focus();
  await page.keyboard.press('Enter');
  await expect(header).toHaveAttribute('aria-sort', 'ascending');
  await expect(first).toContainText('Meera Rao');
  await page.keyboard.press('Space');
  await expect(header).toHaveAttribute('aria-sort', 'descending');
  await expect(first).toContainText('Noah Bennett');
  await expect(header.getByRole('button')).toBeFocused();
  // A column that cannot sort has no button.
  const tags = table.getByRole('columnheader', { name: 'Niche tags' });
  await expect(tags.getByRole('button')).toHaveCount(0);
  await expect(tags).not.toHaveAttribute('aria-sort', /./);
});

for (const path of brands) {
  test(`each control has a visible focus: ${path}`, async ({ page }) => {
    await page.goto(path);
    // A dark accent is not visible on the page, so the ring has the text colour.
    const ring = path.includes('dark')
      ? 'rgb(245, 238, 234)'
      : 'rgb(255, 141, 107)';
    const bad: string[] = [];
    let count = 0;
    for (; count < 150; count++) {
      await page.keyboard.press('Tab');
      const seen = await page.evaluate((ring) => {
        const el = document.activeElement as HTMLElement;
        if (!el || el === document.body || el.dataset.seen) return null;
        el.dataset.seen = '1';
        const style = getComputedStyle(el);
        const visible =
          style.outlineStyle === 'solid' &&
          parseFloat(style.outlineWidth) >= 2 &&
          style.outlineColor === ring;
        // A parent that scrolls or hides its overflow can cut off the ring.
        const reach =
          parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset);
        const box = el.getBoundingClientRect();
        let clipped = false;
        for (let up = el.parentElement; up; up = up.parentElement) {
          if (up === document.body) break;
          if (getComputedStyle(up).overflow === 'visible') continue;
          const area = up.getBoundingClientRect();
          const left = area.left + up.clientLeft;
          const top = area.top + up.clientTop;
          // Half a pixel is a rounding error.
          clipped ||=
            box.left - reach < left - 0.5 ||
            box.top - reach < top - 0.5 ||
            box.right + reach > left + up.clientWidth + 0.5 ||
            box.bottom + reach > top + up.clientHeight + 0.5;
        }
        return {
          visible: visible && !clipped,
          html: `${clipped ? 'cut off: ' : ''}${el.outerHTML.slice(0, 200)}`,
        };
      }, ring);
      if (!seen) break;
      if (!seen.visible) bad.push(seen.html);
    }
    expect(bad).toEqual([]);
    expect(count).toBeGreaterThan(20);
  });
}

test('motion stops with reduced motion', async ({ page }) => {
  const moving = () =>
    page.evaluate(
      () =>
        Array.from(document.querySelectorAll('.ui-root, .ui-root *')).filter(
          (el) => {
            const style = getComputedStyle(el);
            const time = [style.animationDuration, style.transitionDuration]
              .join()
              .split(',')
              .map(parseFloat);
            return (
              (style.animationName !== 'none' && time[0] > 0.01) ||
              Math.max(...time.slice(1)) > 0.01
            );
          }
        ).length
    );
  await page.goto('/design-preview');
  expect(await moving()).toBeGreaterThan(0);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await button(page, 'Rename the list').click();
  await expect(page.getByRole('dialog')).toBeVisible();
  expect(await moving()).toBe(0);
});

test('a bad brand colour does not reach the page', async ({ page }) => {
  const accent = (name: string) =>
    button(page, name).evaluate((el) => getComputedStyle(el).backgroundColor);
  await page.goto('/design-preview?brand=northline');
  await expect(page.getByRole('banner')).toContainText('Northline');
  expect(await accent('Primary')).toBe('rgb(134, 220, 211)');
  // The layers are outside the main content, but they have the same brand.
  await button(page, 'Rename the list').click();
  await expect(page.getByRole('dialog')).toBeVisible();
  expect(await accent('Save')).toBe('rgb(134, 220, 211)');

  await page.goto('/design-preview?brand=bad');
  expect(await accent('Primary')).toBe('rgb(255, 141, 107)');
  expect(await page.content()).not.toContain('bad.example');
});

test('the small screen has the navigation in a panel', async ({ page }) => {
  await page.setViewportSize(phone);
  await page.goto('/design-preview?shell=admin');
  await expect(page.getByRole('navigation')).toHaveCount(0);
  await button(page, 'Menu').click();
  const nav = page.getByRole('dialog').getByRole('navigation');
  await expect(nav.getByRole('link', { name: 'Design' })).toHaveAttribute(
    'aria-current',
    'page'
  );
  await page.keyboard.press('Escape');
  await expect(button(page, 'Menu')).toBeFocused();
});

test('the font is local, and no request goes to an outside host', async ({
  page,
  baseURL,
}) => {
  const outside: string[] = [];
  const errors: string[] = [];
  page.on('request', (request) => {
    if (!/^(data|blob):/.test(request.url()))
      if (!request.url().startsWith(`${baseURL}/`)) outside.push(request.url());
  });
  page.on('console', (message) => {
    if (message.type() === 'error')
      errors.push(`${message.text()} ${message.location().url}`);
  });
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto('/design-preview', { waitUntil: 'networkidle' });
  const loaded = await page.evaluate(async () => {
    await document.fonts.ready;
    return Array.from(document.fonts)
      .filter((font) => font.status === 'loaded')
      .map((font) => font.family.replace(/"/g, ''));
  });
  expect(loaded).toContain('Hanken Grotesk');
  expect(outside).toEqual([]);
  expect(errors).toEqual([]);
});

test('no text on the page says that contact data is certain', async ({
  page,
}) => {
  await page.goto('/design-preview');
  expect(await page.locator('body').innerText()).not.toMatch(
    /verif(y|ied|ication)|boxyhq/i
  );
});

test('production hides the page without DESIGN_PREVIEW', async ({ page }) => {
  const url = `${process.env.DESIGN_CLOSED_URL}/design-preview`;
  expect((await page.goto(url))?.status()).toBe(404);
});
