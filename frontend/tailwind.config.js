/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{vue,js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        surface: {
          950: '#0b0d12',
          900: '#12151d',
          800: '#1a1e29',
          700: '#252b3b',
        },
      },
    },
  },
  plugins: [],
}
