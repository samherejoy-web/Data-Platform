import fs from 'node:fs';
import path from 'node:path';
import ts from 'typescript';
import locale from '../locales/en/common.json';

// A customer never sees these words. "verified" is a claim about data that we do not make.
const FORBIDDEN = /verif(y|ied|ication|ies)|boxyhq/i;

const root = path.join(__dirname, '..');
const FOLDERS = ['components', 'hooks', 'lib', 'models', 'pages'];

// Text that is a name in code: an address, a path, a key or a type. No customer sees it.
const isCode = (text: string) =>
  !/\s/.test(text.trim()) && /[/@:._-]|^[a-z]+([A-Z][a-z]+)*$/.test(text);

/** All text in strings, templates and JSX, but not in imports and comments. */
const textsOf = (file: string) => {
  const source = ts.createSourceFile(
    file,
    fs.readFileSync(file, 'utf8'),
    ts.ScriptTarget.Latest,
    true,
    file.endsWith('x') ? ts.ScriptKind.TSX : ts.ScriptKind.TS
  );
  const found: string[] = [];
  const visit = (node: ts.Node) => {
    if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) return;
    if (
      ts.isStringLiteralLike(node) ||
      ts.isJsxText(node) ||
      ts.isTemplateHead(node) ||
      ts.isTemplateMiddleOrTemplateTail(node)
    ) {
      found.push(node.text);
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

it('finds a forbidden word in this file', () => {
  const texts = textsOf(__filename);
  expect(texts.some((text) => text === 'We verified it')).toBe(true);
  expect(FORBIDDEN.test('We verified it')).toBe(true);
  expect(isCode('We verified it')).toBe(false);
  expect(isCode('Verified')).toBe(false);
});

it('the source has no forbidden word in a text', () => {
  expect(files.length).toBeGreaterThan(100);
  const bad = files.flatMap((file) =>
    textsOf(file)
      .filter((text) => FORBIDDEN.test(text) && !isCode(text))
      .map((text) => `${path.relative(root, file)}: ${text}`)
  );
  expect(bad).toEqual([]);
});

it('the locale file has no forbidden word and no fixed brand name', () => {
  const bad = Object.values(locale).filter(
    (text) => FORBIDDEN.test(text) || text.includes('ProofLead')
  );
  expect(bad).toEqual([]);
});
