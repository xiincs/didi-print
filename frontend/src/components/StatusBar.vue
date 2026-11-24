<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import AppIcon from './AppIcon.vue';
import { useAppStore } from '../stores/app';
import { printerStateText, printerTone } from '../utils/format';

const store = useAppStore();
const now = ref(new Date());
let clockTimer: number | null = null;
let refreshTimer: number | null = null;

onMounted(() => {
  clockTimer = window.setInterval(() => {
    now.value = new Date();
  }, 1000);
  refreshTimer = window.setInterval(() => {
    void store.refreshStatus();
  }, 15000);
});

onBeforeUnmount(() => {
  if (clockTimer !== null) {
    window.clearInterval(clockTimer);
  }
  if (refreshTimer !== null) {
    window.clearInterval(refreshTimer);
  }
});

const state = computed(() => store.printer?.status.state);
const printerName = computed(() => store.printer?.status.printer_name || '打印机');
const stateText = computed(() => printerStateText[state.value ?? 'unknown']);
const tone = computed(() => printerTone(state.value));
const wechatText = computed(() => {
  if (!store.system) {
    return '检测中';
  }
  return store.system.wechat.available ? '已连接' : '未检测到';
});
const pending = computed(() => store.pendingFiles.length);
const clock = computed(() =>
  now.value.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' }),
);
</script>

<template>
  <footer class="status-bar">
    <span class="copyright">©2026 吕明新开发</span>
    <span class="spacer"></span>
    <span class="status-item printer">
      <span class="dot" :class="tone"></span>
      {{ printerName }} · {{ stateText }}
    </span>
    <span class="status-item wechat">微信 {{ wechatText }}</span>
    <span class="status-item pending">待打印 {{ pending }}</span>
    <span class="status-item clock">{{ clock }}</span>
    <span class="status-item">
      <AppIcon name="wifi" :size="16" />
      {{ store.connected ? '已连接' : '重连中' }}
    </span>
  </footer>
</template>

<style scoped>
.status-bar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 18px;
  height: 44px;
  margin: 0 24px 14px;
  padding: 0 16px;
  border-radius: 8px;
  background: #e9f0fd;
  color: #6e87a0;
  font-size: 12px;
  overflow: hidden;
}

.copyright {
  white-space: nowrap;
}

.status-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}

.spacer {
  flex: 1;
}

.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #a4b4c6;
}

.dot.ok {
  background: #2cc077;
}

.dot.warn {
  background: #f0a23a;
}

.dot.bad {
  background: #ec5b5b;
}

@media (max-width: 1200px) {
  .wechat,
  .pending {
    display: none;
  }
}

@media (max-width: 900px) {
  .status-bar {
    gap: 12px;
    margin: 0 10px 10px;
    padding: 0 12px;
    overflow-x: auto;
    font-size: 11.5px;
  }

  .copyright,
  .clock {
    display: none;
  }
}
</style>
