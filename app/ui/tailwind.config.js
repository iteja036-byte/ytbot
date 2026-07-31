/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        surface: {
          dark: '#0a0a0f',
          mid: '#12121a',
          light: '#1a1a2e',
        },
        primary: {
          900: '#0a1628',
          700: '#0f3460',
          500: '#00d4ff',
          300: '#66e6ff',
          100: '#ccf5ff',
        },
        accent: {
          700: '#1a0a2e',
          500: '#7c3aed',
          300: '#a78bfa',
          100: '#ddd6fe',
        },
        tertiary: {
          500: '#f59e0b',
          300: '#fcd34d',
        },
        success: '#10b981',
        warning: '#f59e0b',
        error: '#ef4444',
        info: '#3b82f6',
        text: {
          primary: '#f1f5f9',
          secondary: '#94a3b8',
          muted: '#475569',
        },
      },
      fontFamily: {
        display: ['Orbitron', 'monospace'],
        mono: ['JetBrains Mono', 'monospace'],
        body: ['Inter', 'sans-serif'],
      },
      boxShadow: {
        'glow-sm': '0 0 8px rgba(0, 212, 255, 0.3)',
        'glow-md': '0 0 16px rgba(0, 212, 255, 0.4)',
        'glow-lg': '0 0 32px rgba(0, 212, 255, 0.5)',
        'glow-xl': '0 0 64px rgba(0, 212, 255, 0.6)',
        'glow-accent': '0 0 32px rgba(124, 58, 237, 0.5)',
        'glow-success': '0 0 32px rgba(16, 185, 129, 0.5)',
        'glow-error': '0 0 32px rgba(239, 68, 68, 0.5)',
      },
      animation: {
        'pulse-slow': 'pulse 3s cubic-bezier(0.4, 0, 0.6, 1) infinite',
        'pulse-fast': 'pulse 0.8s cubic-bezier(0.4, 0, 0.6, 1) infinite',
        'float': 'float 3s ease-in-out infinite',
        'spin-slow': 'spin 8s linear infinite',
        'spin-reverse': 'spin 12s linear infinite reverse',
        'glow': 'glow 2s ease-in-out infinite alternate',
        'scan': 'scan 8s linear infinite',
        'shimmer': 'shimmer 2s linear infinite',
      },
      keyframes: {
        float: {
          '0%, 100%': { transform: 'translateY(0px)' },
          '50%': { transform: 'translateY(-10px)' },
        },
        glow: {
          '0%': { boxShadow: '0 0 8px rgba(0, 212, 255, 0.3)' },
          '100%': { boxShadow: '0 0 32px rgba(0, 212, 255, 0.6)' },
        },
        scan: {
          '0%': { transform: 'translateY(-100%)' },
          '100%': { transform: 'translateY(100%)' },
        },
        shimmer: {
          '0%': { backgroundPosition: '-200% 0' },
          '100%': { backgroundPosition: '200% 0' },
        },
      },
      backgroundImage: {
        'gradient-radial': 'radial-gradient(var(--tw-gradient-stops))',
      },
    },
  },
  plugins: [],
};
