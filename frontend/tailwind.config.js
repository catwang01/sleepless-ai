/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx,ts,tsx}'],
  theme: {
    extend: {
      colors: {
        shell: {
          bg: '#f4efe7',
          panel: '#fffdf8',
          line: '#e2d6c4',
          pre: '#faf6ef',
        },
        role: {
          user: '#1d4ed8',
          main: '#15803d',
          codex: '#7e22ce',
          'user-soft': '#eff6ff',
          'main-soft': '#f0fdf4',
          'codex-soft': '#faf5ff',
        },
      },
    },
  },
  plugins: [],
};
