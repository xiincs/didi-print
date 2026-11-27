<script setup lang="ts">
import { onBeforeUnmount, onMounted } from 'vue';
import { RouterView } from 'vue-router';
import AppSidebar from './components/AppSidebar.vue';
import PrintPendingModal from './components/PrintPendingModal.vue';
import { useAppStore } from './stores/app';

const store = useAppStore();
let statusTimer: number | null = null;

onMounted(() => {
  void store.initialize();
  // 侧边栏只显示打印机状态；定时刷新，脱机/缺纸能自己恢复。
  statusTimer = window.setInterval(() => {
    void store.refreshStatus();
  }, 15000);
});

onBeforeUnmount(() => {
  if (statusTimer !== null) {
    window.clearInterval(statusTimer);
  }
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
    </div>
    <PrintPendingModal />
  </div>
</template>
