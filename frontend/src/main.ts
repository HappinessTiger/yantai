import { createApp } from 'vue'
import App from './App.vue'
import './style.css'
import { initializeAppearance } from './appearance'

initializeAppearance()
createApp(App).mount('#app')
