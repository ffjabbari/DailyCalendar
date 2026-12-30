import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Served at https://ffjconsultingllc.com/docs2/dailycalendar/ behind the website's sign-in; the API is /docs2/dailycalendar/api/.
export default defineConfig({ base: '/docs2/dailycalendar/', plugins: [react()], build: { outDir: 'dist', emptyOutDir: true } })
