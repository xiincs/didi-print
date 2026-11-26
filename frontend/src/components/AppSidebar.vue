<script setup lang="ts">
import { computed } from 'vue';
import { RouterLink } from 'vue-router';
import AppIcon from './AppIcon.vue';
import { useAppStore } from '../stores/app';
import { printerStateText, printerTone } from '../utils/format';
import brandIcon from '../assets/proto/brand.png';
import footerArt from '../assets/proto/footer.png';

const store = useAppStore();

const items = [
  { to: '/', label: '首页', icon: 'home' },
  { to: '/content', label: '定制打印', icon: 'spark' },
  { to: '/records', label: '打印记录', icon: 'records' },
  { to: '/settings', label: '设置', icon: 'settings' },
];

const printerName = computed(() => store.printer?.status.printer_name || '打印机');
const printerState = computed(() => store.printer?.status.state ?? 'unknown');
const stateText = computed(() => printerStateText[printerState.value]);
const tone = computed(() => printerTone(printerState.value));
const chipTitle = computed(() => `打印机：${printerName.value}（${stateText.value}）`);
</script>

<template>
  <aside class="sidebar">
    <div class="brand-wrap">
      <RouterLink to="/" class="brand">
        <img :src="brandIcon" class="brand-icon" alt="" />
        <span class="brand-text">
          <strong>滴滴打印</strong>
          <small>家庭打印助手</small>
        </span>
      </RouterLink>
      <div class="printer-chip" :class="tone" :title="chipTitle">
        <span class="dot"></span>
        <span class="printer-name">{{ printerName }}</span>
      </div>
    </div>

    <nav class="nav">
      <RouterLink
        v-for="item in items"
        :key="item.to"
        :to="item.to"
        class="nav-item"
        active-class="active"
        :exact-active-class="item.to === '/' ? 'active' : ''"
      >
        <AppIcon :name="item.icon" :size="20" />
        <span>{{ item.label }}</span>
      </RouterLink>
    </nav>

    <div class="sidebar-footer">
      <img :src="footerArt" class="footer-art" alt="" />
      <p>让打印更简单！<br /><small>— 滴滴打印</small></p>
    </div>
  </aside>
</template>

<style scoped>
.sidebar {
  width: 228px;
  flex: 0 0 228px;
  min-height: 100vh;
  padding: clamp(14px, 3vh, 24px) 18px clamp(12px, 2.4vh, 18px);
  display: flex;
  flex-direction: column;
  gap: clamp(10px, 3vh, 24px);
  background: #f4f8ff;
  border-right: 1px solid rgba(80, 140, 220, 0.1);
  overflow-y: auto;
}

.brand-wrap {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
}

.brand {
  position: relative;
  left: -6px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  color: inherit;
  text-decoration: none;
  text-align: center;
}

.printer-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  padding: 6px 12px;
  border-radius: 999px;
  border: 1px solid rgba(80, 145, 225, 0.16);
  background: #e8f3ff;
  color: #436583;
  font-size: 12px;
  line-height: 1.2;
  white-space: nowrap;
}

.printer-chip .printer-name {
  max-width: 150px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.printer-chip .dot {
  flex: 0 0 auto;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #a4b4c6;
}

.printer-chip.ok .dot {
  background: #2cc077;
}

.printer-chip.warn .dot {
  background: #f0a23a;
}

.printer-chip.bad .dot {
  background: #ec5b5b;
}

.brand-icon {
  width: clamp(56px, 10.5vh, 78px);
  height: clamp(56px, 10.5vh, 78px);
  object-fit: contain;
}

.brand-text {
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  line-height: 1.2;
}

.brand-text strong {
  font-size: 22px;
  letter-spacing: 0.04em;
  color: #16324f;
}

.brand-text small {
  margin-top: 4px;
  font-size: 12px;
  color: #7c93ac;
}

.nav {
  display: flex;
  flex-direction: column;
  gap: clamp(4px, 1.2vh, 8px);
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 13px;
  padding: clamp(8px, 1.6vh, 12px) 16px;
  border-radius: 8px;
  color: #59718c;
  text-decoration: none;
  font-size: 15px;
  font-weight: 500;
  transition: background 0.18s ease, color 0.18s ease;
}

.nav-item:hover {
  background: rgba(56, 130, 246, 0.08);
  color: #1e6ee8;
}

.nav-item.active {
  background: #2f7cf6;
  color: #fff;
}

.sidebar-footer {
  margin-top: auto;
  padding: 0 4px;
  color: #6f89a5;
  text-align: center;
  font-size: 13px;
}

.footer-art {
  width: clamp(104px, 20vh, 152px);
  height: auto;
  object-fit: contain;
}

.sidebar-footer p {
  margin: 4px 0 0;
  line-height: 1.6;
  font-family: 'KaiTi', 'STKaiti', 'Noto Serif SC', serif;
  font-size: 15px;
  color: #5f7fa2;
  transform: rotate(-4deg);
}

.sidebar-footer small {
  font-size: 12px;
  color: #7c93ac;
}

@media (max-width: 900px) {
  .sidebar {
    width: 100%;
    max-width: 100vw;
    flex: 0 0 auto;
    min-width: 0;
    min-height: 0;
    padding: 10px 14px;
    flex-direction: row;
    align-items: center;
    gap: 10px;
    overflow: hidden;
    border-right: none;
    border-bottom: 1px solid rgba(80, 140, 220, 0.12);
    position: sticky;
    top: 0;
    z-index: 20;
  }

  .brand-wrap {
    flex-direction: row;
    align-items: center;
    gap: 8px;
    flex: 0 0 auto;
    min-width: 0;
  }

  .brand {
    flex-direction: row;
    align-items: center;
    gap: 8px;
    flex: 0 0 auto;
    min-width: 0;
    padding-left: 0;
    left: 0;
  }

  .printer-chip {
    padding: 4px 9px;
    font-size: 11.5px;
  }

  .printer-chip .printer-name {
    max-width: 96px;
  }

  .brand-icon {
    width: 40px;
    height: 40px;
  }

  .brand-text strong {
    font-size: 16px;
    white-space: nowrap;
  }

  .brand-text small {
    display: none;
  }

  .nav {
    flex: 1 1 auto;
    min-width: 0;
    margin-left: auto;
    flex-direction: row;
    gap: 2px;
    overflow-x: auto;
    scrollbar-width: none;
  }

  .nav::-webkit-scrollbar {
    display: none;
  }

  .nav-item {
    padding: 9px;
    font-size: 12.5px;
    gap: 7px;
    white-space: nowrap;
  }

  .nav-item :deep(svg) {
    width: 18px;
    height: 18px;
  }

  .sidebar-footer {
    display: none;
  }
}

@media (max-width: 640px) {
  .brand-text {
    display: none;
  }

  .printer-chip {
    display: none;
  }

  .nav {
    margin-left: 0;
  }
}
</style>
