import { useEffect, useState } from 'react';

// 窗口宽度 >= px 时为 true，跟着窗口变。用 window.matchMedia，第一帧就是对的（不等断点回调）。
export function useMinWidth(px) {
  const query = () => (typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(`(min-width: ${px}px)`) : null);
  const [ok, setOk] = useState(() => { const m = query(); return m ? m.matches : true; });
  useEffect(() => {
    const m = query();
    if (!m) return undefined;
    const on = () => setOk(m.matches);
    on();
    m.addEventListener('change', on);
    return () => m.removeEventListener('change', on);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [px]);
  return ok;
}
