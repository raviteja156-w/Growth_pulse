// Safe whitespace/comment minifier for ../static/tw.css. Tailwind's --minify rewrites colours (e.g. #101010 at 50% became #0f0f0f), so it is not used.
const fs = require("fs"), p = __dirname + "/../static/tw.css";
fs.writeFileSync(p, fs.readFileSync(p, "utf8").replace(/\/\*[\s\S]*?\*\//g, "").replace(/\s*\n\s*/g, "").replace(/\s*([{};,])\s*/g, "$1"));
