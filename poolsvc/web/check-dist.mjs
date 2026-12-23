// 检查提交的 dist 是不是用现在的源码打的。不一致就失败：改了源码后运行 npm run build，再把 dist 一起提交。
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { sourceHash } from './source-hash.mjs';

let stamped = '';
try {
  stamped = readFileSync(join(dirname(fileURLToPath(import.meta.url)), 'dist', 'source-hash.txt'), 'utf8').trim();
} catch (e) { /* 没有就当不一致 */ }
const now = sourceHash();
if (stamped !== now) {
  console.error('poolsvc/web/dist is out of date (source hash ' + now.slice(0, 12) + ', dist built from ' + (stamped.slice(0, 12) || 'nothing') + ').');
  console.error('Run "npm run build" in poolsvc/web and commit dist.');
  process.exit(1);
}
console.log('dist matches the source (' + now.slice(0, 12) + ')');