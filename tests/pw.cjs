// 找 playwright-core：先看已安装的，再看 PLAYWRIGHT_CORE 指定的目录，最后找 npx 缓存。
const fs = require("fs"), os = require("os"), path = require("path");
function find() {
  if (process.env.PLAYWRIGHT_CORE) return require(process.env.PLAYWRIGHT_CORE);
  try { return require("playwright-core"); } catch {}
  const root = path.join(os.homedir(), ".npm", "_npx");
  for (const d of fs.existsSync(root) ? fs.readdirSync(root) : []) {
    const p = path.join(root, d, "node_modules", "playwright-core");
    if (fs.existsSync(p)) return require(p);
  }
  throw Error("没找到 playwright-core：先运行 npm i playwright-core，或用 PLAYWRIGHT_CORE 指定目录");
}
module.exports = find();
