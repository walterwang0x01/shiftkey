// 提交的 dist 和源码对不对得上：把源码、样式、入口页、依赖锁文件算成一个哈希，打包时写进 dist/source-hash.txt，
// CI（npm run check-dist）重新算一遍对比。
// 为什么不直接重新打包再比 dist：同一份源码在不同系统、甚至同一系统的两次打包，压缩后的变量名和文件名哈希可能不一样
// （模块顺序不固定），逐字节比较会误报。这个哈希只看输入，换行统一成 LF，在哪个系统上算都一样。
import { createHash } from 'node:crypto';
import { readFileSync, readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = dirname(fileURLToPath(import.meta.url));

function walk(rel) {
  const out = [];
  for (const e of readdirSync(join(root, rel), { withFileTypes: true })) {
    const p = rel + '/' + e.name;
    if (e.isDirectory()) out.push(...walk(p));
    else if (!e.name.endsWith('.test.js')) out.push(p);       // 单元测试不进 dist，改它不用重新打包
  }
  return out;
}

export function sourceHash() {
  const files = [...walk('src'), ...walk('public'), 'index.html', 'vite.config.js', 'package.json', 'package-lock.json'].sort();
  const h = createHash('sha256');
  for (const f of files) {
    h.update(f + '\0' + readFileSync(join(root, f), 'utf8').replace(/\r\n/g, '\n') + '\0');
  }
  return h.digest('hex');
}