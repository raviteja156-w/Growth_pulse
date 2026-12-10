// Same settings the pages used with the Tailwind CDN (see templates/base.html history): the old colour names are remapped to the black + neon-green palette.
// Rebuild after changing classes in templates:  cd tailwind && npm run build
module.exports = {
  content: ["../templates/**/*.html", "../*.py", "../static/*.js"],
  theme: { extend: {
    fontFamily: { sans: ["Poppins", "system-ui", "sans-serif"] },
    colors: {
      slate: { 100: "#FFFFFF", 200: "#E6E6E6", 300: "#A0A0A0", 400: "#8C8C8C", 500: "#6E6E6E", 600: "#4A4A4A", 700: "#303030", 800: "#222222", 900: "#101010" },
      cyan: { 300: "#39FF14", 400: "#39FF14", 500: "#20E83A" }, emerald: { 300: "#39FF14", 400: "#20E83A" },
      violet: { 300: "#D9D9D9", 400: "#3A3A3A", 500: "#3A3A3A" }, amber: { 300: "#F2F2F2", 400: "#5C5C5C", 500: "#5C5C5C" },
      rose: { 300: "#FF6B6B", 400: "#FF4D4D", 600: "#E03131" },
    },
  } },
};
