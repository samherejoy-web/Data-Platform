const nextJest = require('next/jest');

const createJestConfig = nextJest({ dir: './' });

const customJestConfig = {
  moduleDirectories: ['node_modules', '<rootDir>/'],
  moduleNameMapper: {
    '^@/lib/(.*)$': '<rootDir>/lib/$1',
    '^@/components/(.*)$': '<rootDir>/components/$1',
  },
  testEnvironment: 'node',
  testMatch: ['<rootDir>/__tests__/**/*.spec.ts'],
  setupFiles: ['<rootDir>/__tests__/env.ts'],
};

module.exports = async () => ({
  ...(await createJestConfig(customJestConfig)()),
  // These packages have only ES modules, so Jest must convert them.
  transformIgnorePatterns: [
    '/node_modules/(?!(jose|htmlparser2|domutils|domhandler|domelementtype|dom-serializer|entities)/)',
  ],
});
