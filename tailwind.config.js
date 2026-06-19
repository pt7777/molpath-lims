/** @type {import('tailwindcss').Config} */
module.exports = {
  darkMode: "class",
  content: [
    "./frontend/templates/**/*.html",
    "./labor/templates/**/*.html",
    "./templates/**/*.html",
  ],
  theme: {
    extend: {
      // Akzentfarbe in beiden Modi (hell & dunkel).
      colors: {
        brand: {
          DEFAULT: "#2c3e50",
          strong: "#24323f",
        },
      },
    },
  },
  plugins: [],
};
