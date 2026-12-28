const fs = require('fs');
const path = require('path');
const regExp = /\bt\('(.*?)'/gm;
const altRegExp = /\bi18nKey="(.*?)"/gm;
// const authLayoutRegExp =
//   /\bAuthLayout.*\bheading="(.*?)".*\bdescription="(.*?)"/gm;
const authHeadingRegExp = /\bheading="(.*?)"/gm;
const authDescriptionRegExp = /\bdescription="(.*?)"/gm;
const exceptionList = [
  'email-confirmed',
  'allow-only-work-email',
  'confirm-link-expired',
  'token-not-found',
  'sso-failed',
  'terms',
  'privacy',
];

// A text with a number has one key for each plural form.
const PLURALS = ['_one', '_other'];
const isKnown = (id) =>
  id in localeFile || PLURALS.every((end) => id + end in localeFile);
const baseOf = (key) => {
  const end = PLURALS.find((item) => key.endsWith(item));
  return end && !allStrings[key] ? key.slice(0, -end.length) : key;
};

const allStrings = {};

const localeFile = require('./locales/en/common.json');

const files = fs.readdirSync('./', { recursive: true, withFileTypes: true });

let error = false;

files.forEach((file) => {
  if (file.isDirectory()) {
    return;
  }
  if (file.parentPath.includes('node_modules')) {
    return;
  }
  // Only staff see these pages, and their texts are in English.
  if (path.join(file.parentPath, '/').includes('components/admin/')) {
    return;
  }

  if (['.ts', '.tsx'].includes(path.extname(file.name).toLowerCase())) {
    const fileContent = fs.readFileSync(
      path.join(file.parentPath, file.name),
      'utf8'
    );

    (fileContent.match(regExp) || []).forEach((match) => {
      const id = match.replace("t('", '').replace("'", '');
      allStrings[id] = true;
      if (!isKnown(id)) {
        error = true;
        console.error(
          `Missing key: ${path.join(file.parentPath, file.name)} - ${id}`
        );
      }
    });

    (fileContent.match(altRegExp) || []).forEach((match) => {
      const id = match.replace('i18nKey="', '').replace('"', '');
      allStrings[id] = true;
      if (!isKnown(id)) {
        error = true;
        console.error(
          `Missing key: ${path.join(file.parentPath, file.name)} - ${id}`
        );
      }
    });

    [authHeadingRegExp, authDescriptionRegExp].forEach((regExp) => {
      const authGroups = fileContent.match(regExp) || [];
      authGroups.forEach((match) => {
        const parts = match.replace('AuthLayout ', '');
        parts.split(' ').forEach((part) => {
          const id = part.startsWith('heading=')
            ? part.replace('heading="', '').replace('"', '')
            : part.replace('description="', '').replace('"', '');

          allStrings[id] = true;
          if (!isKnown(id)) {
            error = true;
            console.error(
              `Missing key: ${path.join(file.parentPath, file.name)} - ${id}`
            );
          }
        });
      });
    });
  }
});

Object.keys(localeFile).forEach((key) => {
  if (!allStrings[baseOf(key)] && !exceptionList.includes(key)) {
    error = true;
    console.error(`Unused key: ${key}`);
  }
});

if (error) {
  process.exit(1);
}
