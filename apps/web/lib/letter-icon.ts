import type { Brand } from '@/components/shell/BrandProvider';

const LETTER = new RegExp('[\\p{L}\\p{N}]', 'u');

/** A favicon with the first letter of the brand, for a brand without its own favicon. */
export const letterIcon = ({ name, accent, accentInk }: Brand) => {
  const letter = LETTER.exec(name)?.[0].toUpperCase() ?? '';
  const svg =
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">' +
    `<rect width="32" height="32" rx="7" fill="${accent}"/>` +
    '<text x="16" y="23" font-family="sans-serif" font-size="20" font-weight="700" ' +
    `text-anchor="middle" fill="${accentInk}">${letter}</text></svg>`;
  return `data:image/svg+xml,${encodeURIComponent(svg)}`;
};
