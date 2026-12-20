import React, { createContext, useContext } from 'react';

// 全站共用的状态：语言、暗色、会话（谁在用）、跳转。页面里 const { t, isAdmin } = useApp()。
const Ctx = createContext(null);
export const AppProvider = ({ value, children }) => <Ctx.Provider value={value}>{children}</Ctx.Provider>;
export const useApp = () => useContext(Ctx);
