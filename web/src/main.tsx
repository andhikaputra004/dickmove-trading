import { ThemeProvider } from '@openuidev/react-ui'
import '@openuidev/react-ui/styles/index.css'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import './style.css'

createRoot(document.getElementById('root')!).render(
  <ThemeProvider mode="dark"><App /></ThemeProvider>,
)
