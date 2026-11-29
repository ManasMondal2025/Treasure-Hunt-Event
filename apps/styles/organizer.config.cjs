const path = require("node:path");

module.exports = {
  content: [path.join(__dirname, "../organizer-frontend/*.{html,js}")],
  plugins: [require("@tailwindcss/forms"), require("@tailwindcss/container-queries")],
  theme: {
    extend: {
      colors: {
        hud: {
          bg: '#020B12',
          surface: '#06141D',
          panel: '#071923',
          deep: '#041019',
          cyan: '#00E5FF',
          brightCyan: '#18F0FF',
          darkCyan: '#00AFC7',
          borderCyan: 'rgba(0, 229, 255, 0.35)',
          green: '#00F5A0',
          amber: '#FFC44D',
          alert: '#FFB020',
          danger: '#FF4D5A',
          muted: '#82AAB5'
        }
      },
      fontFamily: {
        mono: ['"JetBrains Mono"', 'monospace'],
        tech: ['"Chakra Petch"', 'sans-serif'],
        display: ['"Orbitron"', 'sans-serif']
      }
    }
  }
};
