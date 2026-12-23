import React, { useEffect, useRef } from 'react';
import * as echarts from 'echarts/core';
import { BarChart, LineChart } from 'echarts/charts';
import { GridComponent, TooltipComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

// 只引用用到的图表和组件，echarts 的其余部分不进包。这个文件按页面懒加载。
echarts.use([BarChart, LineChart, GridComponent, TooltipComponent, CanvasRenderer]);

export default function Chart({ option, height = 280, dark }) {
  const el = useRef(null);
  const chart = useRef(null);
  useEffect(() => {
    chart.current = echarts.init(el.current, null, { renderer: 'canvas' });
    const ro = new ResizeObserver(() => chart.current && chart.current.resize());
    ro.observe(el.current);
    return () => { ro.disconnect(); chart.current.dispose(); chart.current = null; };
  }, []);
  useEffect(() => {
    chart.current.setOption({ backgroundColor: 'transparent', textStyle: { color: dark ? '#a6a6a6' : '#666' }, animationDuration: 400, ...option }, true);
  }, [option, dark]);
  return <div ref={el} style={{ width: '100%', height }} />;
}
