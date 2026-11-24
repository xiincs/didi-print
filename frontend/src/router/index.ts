import { createRouter, createWebHistory } from 'vue-router';
import HomeView from '../views/HomeView.vue';
import ContentView from '../views/ContentView.vue';
import RecordsView from '../views/RecordsView.vue';
import HelpView from '../views/HelpView.vue';
import SettingsView from '../views/SettingsView.vue';

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'home', component: HomeView },
    { path: '/content', name: 'content', component: ContentView },
    { path: '/records', name: 'records', component: RecordsView },
    { path: '/help', name: 'help', component: HelpView },
    { path: '/settings', name: 'settings', component: SettingsView },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
  scrollBehavior() {
    return { top: 0 };
  },
});
