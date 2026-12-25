import { loadDiagramLibrary } from '@bisheng/diagram-runtime';

// 动态加载 mermaid
export const loadScript = (fileName: 'echarts' | 'mermaid') =>
    loadDiagramLibrary(fileName, { baseUrl: __APP_ENV__.BASE_URL });
