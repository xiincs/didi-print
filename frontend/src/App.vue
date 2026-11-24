<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue';
import { RouterView } from 'vue-router';
import AppSidebar from './components/AppSidebar.vue';
import StatusBar from './components/StatusBar.vue';
import { useAppStore } from './stores/app';

const store = useAppStore();

onMounted(() => {
  void store.initialize();
});

onBeforeUnmount(() => {
  store.disconnectEvents();
});
</script>

<template>
  <div class="app-shell">
    <AppSidebar />
    <div class="app-stage">
      <main class="app-content">
        <RouterView />
      </main>
      <StatusBar />
    </div>
  </div>
</template>
