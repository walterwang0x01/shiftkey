import { useCallback, useEffect, useRef, useState } from 'react';

// 取数：loading / error / data，reload() 重新取。fn 变了（依赖变了）自动重取，旧请求的结果丢掉。
export function useLoad(fn, deps) {
  const [state, setState] = useState({ loading: true, error: null, data: null });
  const seq = useRef(0);
  const run = useCallback(() => {
    const mine = ++seq.current;
    setState((s) => ({ ...s, loading: true, error: null }));
    fn().then(
      (data) => { if (mine === seq.current) setState({ loading: false, error: null, data }); },
      (error) => { if (mine === seq.current) setState({ loading: false, error, data: null }); },
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  useEffect(() => { run(); return () => { seq.current += 1; }; }, [run]);
  return { ...state, reload: run };
}
