import { createRouter, createWebHistory } from 'vue-router'
import GalleryView from '@/views/GalleryView.vue'
import DedupView from '@/views/DedupView.vue'
import OrganizeView from '@/views/OrganizeView.vue'
import ReverseSearchView from '@/views/ReverseSearchView.vue'
import LocationsView from '@/views/LocationsView.vue'
import WorkersTasksView from '@/views/WorkersTasksView.vue'
import SettingsView from '@/views/SettingsView.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'gallery', component: GalleryView },
    { path: '/dedup', name: 'dedup', component: DedupView },
    { path: '/organize', name: 'organize', component: OrganizeView },
    { path: '/reverse-search', name: 'reverse-search', component: ReverseSearchView },
    { path: '/locations', name: 'locations', component: LocationsView },
    { path: '/workers', name: 'workers', component: WorkersTasksView },
    { path: '/settings', name: 'settings', component: SettingsView },
  ],
})
