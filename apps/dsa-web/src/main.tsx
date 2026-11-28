import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { ThemeProvider } from './components/theme/ThemeProvider'

/**
 * 页面一直开着、后端重新构建前端之后，旧的 JS chunk 已经不存在，
 * 此时点任何懒加载路由（/workbench/stock/xxx、/screening…）都会「点了没反应」——
 * 动态 import 失败被吞掉了。Vite 会抛 `vite:preloadError`，这里整页刷新拿最新入口，
 * 避免用户以为是按钮坏了。
 */
window.addEventListener('vite:preloadError', (event) => {
  event.preventDefault()
  window.location.reload()
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ThemeProvider>
      <App />
    </ThemeProvider>
  </StrictMode>,
)
