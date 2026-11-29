const path = require("node:path");

module.exports = {
  content: [path.join(__dirname, "../team-frontend/*.{html,js}")],
  plugins: [require("@tailwindcss/forms"), require("@tailwindcss/container-queries")],
  theme: {
    extend: {
      colors: {
        cyber: {
          black: '#02050b',
          navy: '#050f1e',
          card: 'rgba(5, 15, 30, 0.92)',
          cyan: '#00eaff',
          cyanBright: '#00f0ff',
          cyanGlow: '#00eaff88',
          cyanDark: '#004753',
          green: '#00e676',
          amber: '#ffb300',
          muted: '#456882'
        }
      },
      fontFamily: {
        orbitron: ['Orbitron', 'sans-serif'],
        rajdhani: ['Rajdhani', 'sans-serif'],
        mono: ['Share Tech Mono', 'monospace'],
        grotesk: ['Space Grotesk', 'sans-serif'],
        jetbrains: ['JetBrains Mono', 'monospace']
      }
    }
  }
};
