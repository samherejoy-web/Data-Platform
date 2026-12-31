import { ownPath } from '@/lib/own-path';

it.each(['/', '/admin', '/teams/a/search?view=1&x=%2F'])(
  'accepts the path %s of our site',
  (path) => {
    expect(ownPath(path)).toBe(path);
  }
);

it.each([
  undefined,
  ['/admin'],
  '',
  'admin',
  'https://evil.example/',
  'javascript:alert(1)',
  '//evil.example',
  '/\\evil.example',
  '/\t/evil.example',
  '/.//evil.example',
  '/a/..//evil.example',
])('refuses %j', (value) => {
  expect(ownPath(value)).toBeUndefined();
});
