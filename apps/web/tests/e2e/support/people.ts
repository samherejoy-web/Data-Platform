import { type Page, expect } from '@playwright/test';
import { core, origin } from './staff';

/** Loads the persons through the API. The import page has its own tests. */
export const importPeople = async (
  page: Page,
  header: string[],
  people: string[]
) => {
  const imports = `${core}/imports`;
  const headers = { origin };
  const text = [header.join(','), ...people].join('\n');
  const made = await page.request.post(imports, {
    headers,
    data: {
      filename: 'people.csv',
      size_bytes: text.length,
      source_name: 'Browser test',
    },
  });
  expect(made.status(), await made.text()).toBe(201);
  const batch = `${imports}/${(await made.json()).id}`;
  const read = async () => (await page.request.get(batch)).json();
  const until = async (status: string) => {
    await expect
      .poll(async () => (await read()).status, { timeout: 30_000 })
      .toBe(status);
    return read();
  };
  const part = await page.request.put(`${batch}/parts/1`, {
    headers: { ...headers, 'content-type': 'application/octet-stream' },
    data: Buffer.from(text),
  });
  expect(part.status()).toBe(204);
  await page.request.post(`${batch}/complete`, { headers });
  let now = await until('mapping');
  const mapping = header.map((key, position) => ({
    position,
    action: 'map',
    key,
  }));
  const saved = await page.request.put(`${batch}/mapping`, {
    headers,
    data: { version: now.version, mapping },
  });
  expect((await saved.json()).problems, await saved.text()).toEqual({});
  for (const [step, status] of [
    ['dry-run', 'ready'],
    ['start', 'done'],
  ]) {
    now = await read();
    const sent = await page.request.post(`${batch}/${step}`, {
      headers,
      data: { version: now.version },
    });
    expect(sent.ok(), await sent.text()).toBe(true);
    now = await until(status);
  }
  expect(now.counts.created).toBe(people.length);
};
