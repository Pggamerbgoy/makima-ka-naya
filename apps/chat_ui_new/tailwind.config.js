/** @type {import('tailwindcss').Config} */
// Colors are RGB channel variables defined in src/styles/tokens.css so that
// opacity utilities (bg-canvas/80) work in both themes.
const token = (name) => `rgb(var(--c-${name}) / <alpha-value>)`;

export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        canvas: token('canvas'),
        panel: token('panel'),
        raised: token('raised'),
        overlay: token('overlay'),
        line: { DEFAULT: token('line'), strong: token('line-strong') },
        ink: { DEFAULT: token('ink'), dim: token('ink-dim'), faint: token('ink-faint') },
        accent: { DEFAULT: token('accent'), ink: token('accent-ink') },
        ok: token('ok'),
        warn: token('warn'),
        danger: token('danger'),
        info: token('info'),
      },
      fontFamily: {
        sans: ['var(--font-sans)'],
        mono: ['var(--font-mono)'],
      },
      borderRadius: {
        sm: 'var(--r-sm)',
        md: 'var(--r-md)',
        lg: 'var(--r-lg)',
      },
      boxShadow: {
        pop: 'var(--shadow-pop)',
      },
    },
  },
  plugins: [],
};
