import { createPinia } from 'pinia'
import { createApp } from 'vue'
import dayjs from 'dayjs'
import 'dayjs/locale/zh-cn'

import App from './App.vue'
import { registerServiceWorker, watchConnectivity } from './pwa'
import { router } from './router'
import './style.css'

// 全局注册中文语言包，确保 Ant Design 日历与时间选择器地道中文呈现
dayjs.locale('zh-cn')

watchConnectivity()
registerServiceWorker()

createApp(App).use(createPinia()).use(router).mount('#app')
