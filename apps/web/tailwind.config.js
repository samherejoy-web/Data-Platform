module.exports = {
  content: [
    './pages/**/*.{js,ts,jsx,tsx}',
    './components/**/*.{js,ts,jsx,tsx}',
  ],
  theme: {
    extend: {
      // The names of the tokens in styles/tokens.css.
      colors: Object.fromEntries(
        [
          ...['bg', 'p1', 'p2', 'ln', 'lc', 'ink', 'mut', 'no', 'on-no'],
          ...['ok', 'warn', 'ac', 'on', 'act', 'ach', 'ace'],
        ].map((name) => [name, `var(--${name})`])
      ),
      keyframes: {
        'ui-in': { from: { opacity: '0', transform: 'translateY(4px)' } },
        'ui-slide': {
          from: { transform: 'translateX(-100%)' },
          to: { transform: 'translateX(300%)' },
        },
      },
      animation: {
        'ui-in': 'ui-in 140ms ease-out',
        'ui-slide': 'ui-slide 1.2s ease-in-out infinite',
      },
    },
  },
};
