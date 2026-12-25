/* eslint @typescript-eslint/no-var-requires: "off" */
const { i18n } = require('./next-i18next.config');

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  // "make lint-web" does the lint. The container build does not have eslint.
  eslint: { ignoreDuringBuilds: true },
  // The container needs only the files in .next/standalone.
  output: 'standalone',
  outputFileTracingRoot: __dirname,
  outputFileTracingIncludes: {
    '/**': [
      './locales/**',
      // The staff commands.
      './scripts/staff-grant.mts',
      './scripts/team-domain.mjs',
      './lib/email/freeEmailService.json',
    ],
  },
  outputFileTracingExcludes: { '*': ['./node_modules/@img/**'] },
  images: {
    // The app has only small images. So the image library (sharp) is not necessary.
    unoptimized: true,
    remotePatterns: [
      {
        protocol: 'https',
        hostname: 'files.stripe.com',
      },
    ],
  },
  i18n,
  rewrites: async () => {
    return [
      {
        source: '/.well-known/saml.cer',
        destination: '/api/well-known/saml.cer',
      },
      {
        source: '/.well-known/saml-configuration',
        destination: '/well-known/saml-configuration',
      },
    ];
  },
  async headers() {
    return [
      {
        source: '/(.*?)',
        headers: [
          {
            key: 'Strict-Transport-Security',
            value: 'max-age=31536000; includeSubDomains;',
          },
          {
            key: 'X-Frame-Options',
            value: 'SAMEORIGIN',
          },
          {
            key: 'X-Content-Type-Options',
            value: 'nosniff',
          },
        ],
      },
    ];
  },
};

module.exports = nextConfig;
