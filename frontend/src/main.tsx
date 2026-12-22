import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@/styles/globals.css'
import { followSystem, readAppearance, showAppearance } from '@/utils/appearance'
import App from './App.tsx'

showAppearance(readAppearance())
followSystem()

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
