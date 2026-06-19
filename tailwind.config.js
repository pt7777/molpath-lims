/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./frontend/templates/**/*.html",
    "./labor/templates/**/*.html",
    "./templates/**/*.html",
  ],
  theme: {
    extend: {
      // Klinische, ruhige Akzentfarbe – wird in Schritt 1 ausgebaut.
      colors: {
        brand: {
          DEFAULT: "#0d9488", // teal-600
        },
      },
    },
  },
  plugins: [],
};
