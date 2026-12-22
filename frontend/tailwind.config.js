/** @type {import('tailwindcss').Config} */
export default {
  darkMode: 'class',
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        // Exact theantbox.com luminous lavender-white light theme & plum-charcoal dark theme.
        canvas: {
          DEFAULT: '#FBF9FE',
          dark: '#16121A',
        },
        surface: {
          DEFAULT: '#FFFFFF',
          muted: '#F6F1FC',
          dark: '#211B27',
          'dark-muted': '#2A2232',
        },
        ink: {
          DEFAULT: '#16121B',
          secondary: '#6B6275',
          dark: '#F8F5FC',
        },
        line: {
          DEFAULT: '#E9E0F3',
          dark: '#382E44',
        },
        accent: {
          50: '#FAF5FF',
          100: '#F2E7FE',
          200: '#E5CEFD',
          300: '#D0A5FA',
          400: '#B26FF5',
          500: '#9333EA',
          600: '#7E22CE',
          700: '#6B21A8',
        },
        success: {
          DEFAULT: '#15803D',
          soft: '#ECFDF3',
        },
        warning: {
          DEFAULT: '#B45309',
          soft: '#FFFBEB',
        },
        danger: {
          DEFAULT: '#BE123C',
          soft: '#FFF1F2',
        },
      },
      fontFamily: {
        sans: ['Inter', 'system-ui', '-apple-system', 'Segoe UI', 'Roboto', 'sans-serif'],
        mono: ['JetBrains Mono', 'ui-monospace', 'SFMono-Regular', 'Menlo', 'monospace'],
      },
      boxShadow: {
        card: '0 1px 3px rgba(22, 18, 27, 0.04), 0 0 0 1px rgba(147, 51, 234, 0.03)',
        'card-hover': '0 10px 28px -8px rgba(126, 34, 206, 0.14)',
        pill: '0 1px 4px rgba(22, 18, 27, 0.06)',
        glow: '0 8px 24px -6px rgba(147, 51, 234, 0.42)',
      },
    },
  },
  plugins: [],
};
