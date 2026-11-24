<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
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
    <span class="status-item">
      <span class="dot" :class="tone"></span>
      {{ printerName }} · {{ stateText }}
    </span>
    <span class="status-item">微信 {{ wechatText }}</span>
    <span class="status-item">待打印 {{ pending }}</span>
    <span class="spacer"></span>
    <span class="status-item clock">{{ clock }}</span>
    <span class="status-item">
      <span class="dot" :class="store.connected ? 'ok' : 'warn'"></span>
      {{ store.connected ? '已连接' : '重连中' }}
    </span>
  </footer>
</template>

<style scoped>
.status-bar {
  display: flex;
  align-items: center;
  gap: 22px;
  min-height: 42px;
  padding: 0 28px;
  border-top: 1px solid rgba(80, 140, 220, 0.14);
  background: rgba(255, 255, 255, 0.72);
  color: #6e87a0;
  font-size: 12.5px;
  backdrop-filter: blur(14px);
}

.status-item {
  display: inline-flex;
  align-items: center;
  gap: 7px;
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
  box-shadow: 0 0 0 4px rgba(44, 192, 119, 0.12);
}

.dot.warn {
  background: #f0a23a;
  box-shadow: 0 0 0 4px rgba(240, 162, 58, 0.14);
}

.dot.bad {
  background: #ec5b5b;
  box-shadow: 0 0 0 4px rgba(236, 91, 91, 0.14);
}

@media (max-width: 900px) {
  .status-bar {
    gap: 12px;
    padding: 0 14px;
    overflow-x: auto;
    font-size: 11.5px;
  }

  .clock {
    display: none;
  }
}
</style>
