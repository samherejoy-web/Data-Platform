import { ASSET_KEY } from '@/components/shell/BrandProvider';
import { api } from '@/lib/api';
import { brandAsset } from '@/lib/brand';
import { ApiError } from '@/lib/errors';
import { limitAddress } from '@/lib/limits';

const TYPES: Record<string, string> = {
  png: 'image/png',
  jpg: 'image/jpeg',
  webp: 'image/webp',
  svg: 'image/svg+xml',
};

export default api({
  GET: async (req, res) => {
    const { key } = req.query;
    if (typeof key !== 'string' || !ASSET_KEY.test(key)) {
      throw new ApiError(404, 'This file does not exist.');
    }
    await limitAddress(req, res, 'core');
    const file = await brandAsset(key).catch(() => {
      throw new ApiError(502, 'The file is not available. Try again.');
    });
    if (!file) throw new ApiError(404, 'This file does not exist.');

    res.setHeader('content-type', TYPES[key.split('.')[1]]);
    // The key is the hash of the content, so the file never changes.
    res.setHeader('cache-control', 'public, max-age=31536000, immutable');
    res.setHeader('x-content-type-options', 'nosniff');
    // An SVG file can open as a page. Then it can load and run nothing.
    res.setHeader(
      'content-security-policy',
      "default-src 'none'; style-src 'unsafe-inline'"
    );
    // A mail program on another site shows the logo.
    res.setHeader('cross-origin-resource-policy', 'cross-origin');
    res.end(file);
  },
});
