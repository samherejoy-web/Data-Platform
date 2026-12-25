import fs from 'node:fs';
import path from 'node:path';
import ts from 'typescript';
import locale from '../locales/en/common.json';

// A customer never sees these words. "verified" is a claim about data that we do not make.
const FORBIDDEN = /verif(y|ied|ication|ies)|boxyhq/i;

const root = path.join(__dirname, '..');
const FOLDERS = ['components', 'hooks', 'lib', 'models', 'pages'];

// These strings are names in code. No customer sees them. JSX text has no exception.
const CODE_NAMES = [
  'https://www.google.com/recaptcha/api/siteverify?',
  '/api/auth/sso/verify',
  'boxyhq-saml',
];

type Text = { text: string; inJsx: boolean };

/** All text in strings, templates and JSX, but not in imports and comments. */
const textsOf = (file: string, content = fs.readFileSync(file, 'utf8')) => {
  const source = ts.createSourceFile(
    file,
    content,
    ts.ScriptTarget.Latest,
    true,
    file.endsWith('x') ? ts.ScriptKind.TSX : ts.ScriptKind.TS
  );
  const found: Text[] = [];
  const visit = (node: ts.Node) => {
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) return;
    if (
      ts.isStringLiteralLike(node) ||
      ts.isJsxText(node) ||
      ts.isTemplateHead(node) ||
      ts.isTemplateMiddleOrTemplateTail(node)
    ) {
      found.push({ text: node.text, inJsx: ts.isJsxText(node) });
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return found;
};

const files = FOLDERS.flatMap((folder) =>
  fs
    .readdirSync(path.join(root, folder), { recursive: true })
    .map((name) => path.join(root, folder, String(name)))
    .filter((name) => /\.tsx?$/.test(name))
);

const badTextsOf = (file: string, content?: string) =>
  textsOf(file, content)
    .filter(
      ({ text, inJsx }) =>
        FORBIDDEN.test(text) && (inJsx || !CODE_NAMES.includes(text))
    )
    .map(({ text }) => `${path.relative(root, file)}: ${text.trim()}`);

it.each([
  '<b>verified</b>',
  '<b>Verified:</b>',
  "<b title='verified' />",
  '<b>{`${x} verified.`}</b>',
  "say('We verified it')",
])('finds the word in %s', (content) => {
  expect(badTextsOf(path.join(root, 'x.tsx'), content)).toHaveLength(1);
});

it('the source has no forbidden word in a text', () => {
  expect(files.length).toBeGreaterThan(100);
  expect(files.flatMap((file) => badTextsOf(file))).toEqual([]);
});

it('the locale file has no forbidden word and no fixed brand name', () => {
  const bad = Object.values(locale).filter(
    (text) => FORBIDDEN.test(text) || text.includes('ProofLead')
  );
  expect(bad).toEqual([]);
});
