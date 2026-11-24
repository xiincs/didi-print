<script setup lang="ts">
import { RouterLink } from 'vue-router';
import AppIcon from './AppIcon.vue';

const items = [
  { to: '/', label: '首页', icon: 'home' },
  { to: '/records', label: '打印记录', icon: 'records' },
  { to: '/help', label: '帮助中心', icon: 'help' },
  { to: '/settings', label: '设置', icon: 'settings' },
];
</script>

<template>
  <aside class="sidebar">
    <RouterLink to="/" class="brand">
      <span class="brand-mark">
        <AppIcon name="printer" :size="30" />
      </span>
      <span class="brand-text">
        <strong>滴滴打印</strong>
        <small>家庭打印助手</small>
      </span>
    </RouterLink>

    <nav class="nav">
      <RouterLink
        v-for="item in items"
        :key="item.to"
        :to="item.to"
        class="nav-item"
        active-class="active"
        :exact-active-class="item.to === '/' ? 'active' : ''"
      >
        <AppIcon :name="item.icon" />
        <span>{{ item.label }}</span>
      </RouterLink>
    </nav>

    <div class="sidebar-footer">
      <div class="mini-illustration">
        <span class="paper"></span>
        <AppIcon name="printer" :size="46" />
      </div>
      <p>让打印更简单！<br /><small>— 滴滴打印</small></p>
    </div>
  </aside>
</template>

<style scoped>
.sidebar {
  width: 228px;
  flex: 0 0 228px;
  min-height: 100vh;
  padding: 30px 20px 24px;
  display: flex;
  flex-direction: column;
  gap: 30px;
  background: rgba(255, 255, 255, 0.82);
  backdrop-filter: blur(20px);
  border-right: 1px solid rgba(80, 140, 220, 0.12);
}

.brand {
  display: flex;
  align-items: center;
  gap: 12px;
  color: inherit;
  text-decoration: none;
}

.brand-mark {
  width: 58px;
  height: 58px;
  border-radius: 18px;
  display: grid;
  place-items: center;
  color: #fff;
  background: linear-gradient(145deg, #5ea4ff, #2374ef);
  box-shadow: 0 10px 22px rgba(35, 116, 239, 0.28);
}

.brand-text {
  display: flex;
  flex-direction: column;
  line-height: 1.2;
}

.brand-text strong {
  font-size: 21px;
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
  gap: 8px;
}

.nav-item {
  display: flex;
  align-items: center;
  gap: 13px;
  padding: 13px 16px;
  border-radius: 14px;
  color: #59718c;
  text-decoration: none;
  font-size: 15px;
  font-weight: 500;
  transition: background 0.18s ease, color 0.18s ease, transform 0.18s ease;
}

.nav-item:hover {
  background: rgba(56, 130, 246, 0.08);
  color: #1e6ee8;
}

.nav-item.active {
  background: linear-gradient(135deg, #3182f6, #1f6fed);
  color: #fff;
  box-shadow: 0 10px 20px rgba(31, 111, 237, 0.24);
}

.sidebar-footer {
  margin-top: auto;
  padding: 16px 12px 4px;
  color: #6f89a5;
  text-align: center;
  font-size: 13px;
}

.mini-illustration {
  position: relative;
  height: 72px;
  display: grid;
  place-items: center;
  color: #2f7cf6;
}

.mini-illustration .paper {
  position: absolute;
  top: 2px;
  width: 36px;
  height: 26px;
  border-radius: 5px;
  background: #fff;
  border: 1px solid rgba(47, 124, 246, 0.22);
}

.sidebar-footer p {
  margin: 12px 0 0;
  line-height: 1.7;
}

@media (max-width: 900px) {
  .sidebar {
    width: 100%;
    max-width: 100vw;
    flex: 0 0 auto;
    min-width: 0;
    min-height: 0;
    padding: 12px 14px;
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

  .brand {
    flex: 0 0 auto;
    min-width: 0;
  }

  .brand-mark {
    width: 40px;
    height: 40px;
    border-radius: 13px;
  }

  .brand-mark :deep(svg) {
    width: 22px;
    height: 22px;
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
    padding: 9px 9px;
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

  .nav {
    margin-left: 0;
  }
}
</style>
