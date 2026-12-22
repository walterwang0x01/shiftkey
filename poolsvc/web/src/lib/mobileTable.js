// 窄屏表格变卡片：CSS（base.css）把每行排成一张卡，每个格子左边显示列名。
// 列名从表头来，这里把它写到每个格子的 data-label 上。antd 的表格不带这个属性，所以统一在外壳里补，页面不用改。
// 只认普通数据行；空表占位行、展开行、测量行不动。

const SKIP_ROW = /ant-table-(placeholder|expanded-row|measure-row)/;

export function headerLabels(table) {
  return Array.from(table.querySelectorAll('thead th')).map((th) => (th.textContent || '').trim());
}

// table 要有 querySelectorAll；格子要有 setAttribute / getAttribute。返回改了多少个格子。
export function labelTable(table) {
  const labels = headerLabels(table);
  if (!labels.length) return 0;
  let n = 0;
  for (const tr of Array.from(table.querySelectorAll('tbody > tr'))) {
    if (SKIP_ROW.test(tr.className || '')) continue;
    Array.from(tr.children).forEach((td, i) => {
      const want = labels[i] || '';
      if (td.getAttribute('data-label') !== want) { td.setAttribute('data-label', want); n += 1; }
    });
  }
  return n;
}

export function labelAll(root) {
  let n = 0;
  for (const table of Array.from(root.querySelectorAll('.ant-table table'))) n += labelTable(table);
  return n;
}

// 盯着页面：表格内容一变就重新补一遍（合并到下一帧，避免重复算）。返回停止函数。
export function watchTables(root = document.body) {
  let queued = false;
  const run = () => { queued = false; labelAll(root); };
  const mo = new MutationObserver(() => { if (!queued) { queued = true; requestAnimationFrame(run); } });
  mo.observe(root, { childList: true, subtree: true });
  run();
  return () => mo.disconnect();
}
