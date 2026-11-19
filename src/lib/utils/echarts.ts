// Import through `await import('$lib/utils/echarts')` so ECharts stays out of the initial bundle.
import { use } from 'echarts/core';
import { BarChart, GraphChart, PieChart } from 'echarts/charts';
import { GridComponent, LegendComponent, TooltipComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

use([BarChart, GraphChart, PieChart, GridComponent, LegendComponent, TooltipComponent, CanvasRenderer]);

export * from 'echarts/core';
