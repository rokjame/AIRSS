import { createRouter, createWebHistory } from 'vue-router'

import AiView from '@/views/AiView.vue'
import HomeView from '@/views/HomeView.vue'
import LoginView from '@/views/LoginView.vue'
import ProfileView from '@/views/ProfileView.vue'
import ReadingStatsView from '@/views/ReadingStatsView.vue'
import ReadingView from '@/views/ReadingView.vue'
import RulesView from '@/views/RulesView.vue'
import SettingsView from '@/views/SettingsView.vue'
import SubscriptionsView from '@/views/SubscriptionsView.vue'
import UserAdminView from '@/views/UserAdminView.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/home' },
    { path: '/home', name: 'home', component: HomeView },
    { path: '/login', name: 'login', component: LoginView, meta: { public: true } },
    {
      path: '/unread',
      name: 'unread',
      component: ReadingView,
      props: { filter: 'unread' },
    },
    {
      path: '/all',
      name: 'all',
      component: ReadingView,
      props: { filter: 'all' },
    },
    {
      path: '/favorites',
      name: 'favorites',
      component: ReadingView,
      props: { filter: 'favorite' },
    },
    {
      path: '/read-later',
      name: 'read-later',
      component: ReadingView,
      props: { filter: 'read_later' },
    },
    {
      path: '/a/:id',
      name: 'article',
      component: ReadingView,
      props: (route) => ({ filter: 'unread', articleId: Number(route.params.id) }),
    },
    { path: '/subscriptions', name: 'subscriptions', component: SubscriptionsView },
    { path: '/stats', name: 'stats', component: ReadingStatsView },
    { path: '/rules', name: 'rules', component: RulesView },
    { path: '/ai', name: 'ai', component: AiView },
    { path: '/settings', name: 'settings', component: SettingsView },
    { path: '/admin/users', name: 'admin-users', component: UserAdminView },
    { path: '/me', name: 'me', component: ProfileView },
    { path: '/:pathMatch(.*)*', redirect: '/home' },
  ],
})
