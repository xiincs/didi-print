<script setup lang="ts">
import { computed, onMounted } from 'vue';
import AppIcon from '../components/AppIcon.vue';
import { useAppStore } from '../stores/app';
import { printerStateText } from '../utils/format';

const store = useAppStore();

onMounted(() => {
  void store.refreshStatus();
});

const status = computed(() => store.system);
const capabilities = computed(() => store.system?.printer_capabilities ?? store.printer?.capabilities);
const capabilityText = computed(() => {
  const caps = capabilities.value;
  if (!caps || caps.source === 'unknown') {
    return '—';
  }
  const parts: string[] = [];
  if (caps.supports_color === true) {
    parts.push('彩色');
  } else if (caps.supports_color === false) {
    parts.push('仅黑白');
  }
  if (caps.supports_duplex === true) {
    parts.push('自动双面');
  } else if (caps.supports_duplex === false) {
    parts.push('单面');
  }
  if (caps.papers.length > 0) {
    parts.push(caps.papers.join('/'));
  }
  return parts.length > 0 ? parts.join(' · ') : '—';
});
</script>

<template>
  <div class="page">
    <header class="page-head">
      <div>
        <p class="eyebrow">设置与状态</p>
        <h1>这台打印助手</h1>
      </div>
      <button type="button" class="ghost-button" @click="store.refreshStatus()">
        <AppIcon name="settings" :size="18" />
        刷新
      </button>
    </header>

    <section class="grid">
      <article class="card">
        <div class="card-title">
          <AppIcon name="printer" :size="20" />
          <h2>打印机</h2>
        </div>
        <dl>
          <div>
            <dt>名称</dt>
            <dd>{{ store.printer?.status.printer_name || status?.printer.printer_name || '—' }}</dd>
          </div>
          <div>
            <dt>状态</dt>
            <dd>
              <span class="dot" :class="status?.printer.state === 'online' ? 'ok' : 'warn'"></span>
              {{ printerStateText[status?.printer.state ?? 'unknown'] }}
              <small v-if="status?.printer.queue_jobs !== null">
                · 队列 {{ status?.printer.queue_jobs ?? 0 }}
              </small>
            </dd>
          </div>
          <div>
            <dt>能力</dt>
            <dd>{{ capabilityText }}</dd>
          </div>
        </dl>
      </article>

      <article class="card">
        <div class="card-title">
          <AppIcon name="spark" :size="20" />
          <h2>智能助手</h2>
        </div>
        <dl>
          <div>
            <dt>状态</dt>
            <dd>{{ status?.agent.llm_ready ? '已启用' : '仅本地指令' }}</dd>
          </div>
          <div>
            <dt>古诗搜索</dt>
            <dd>{{ status?.agent.llm_ready ? '可用' : '不可用' }}</dd>
          </div>
        </dl>
      </article>

      <article class="card">
        <div class="card-title">
          <AppIcon name="file" :size="20" />
          <h2>微信文件</h2>
        </div>
        <dl>
          <div>
            <dt>监听目录</dt>
            <dd>{{ status?.wechat.available ? '已检测到' : '未检测到' }}</dd>
          </div>
          <div>
            <dt>账号目录</dt>
            <dd>{{ status?.wechat.account_count ?? 0 }} 个</dd>
          </div>
          <div>
            <dt>后台监听</dt>
            <dd>{{ status?.watcher_running ? '运行中' : '未运行' }}</dd>
          </div>
          <div>
            <dt>待打印</dt>
            <dd>{{ status?.pending_files ?? store.pendingFiles.length }} 个</dd>
          </div>
        </dl>
      </article>

      <article class="card">
        <div class="card-title">
          <AppIcon name="home" :size="20" />
          <h2>本机服务</h2>
        </div>
        <dl>
          <div>
            <dt>版本</dt>
            <dd>{{ status?.service.version || '0.1.0' }}</dd>
          </div>
          <div>
            <dt>手机访问</dt>
            <dd>同一 WiFi 下打开 http://电脑IP:8080</dd>
          </div>
        </dl>
      </article>
    </section>
  </div>
</template>

<style scoped>
.page {
  max-width: 1380px;
  margin: 0 auto;
  padding: 16px 24px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.eyebrow {
  margin: 0 0 8px;
  font-size: 12px;
  letter-spacing: 0.2em;
  color: #4a80c0;
  font-weight: 600;
}

.page-head h1 {
  margin: 0;
  font-size: 32px;
  color: #143253;
}

.ghost-button {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  border: 1px solid #dfeafa;
  background: #fff;
  color: #3f6f9f;
  border-radius: 8px;
  padding: 9px 14px;
  font-size: 13px;
  cursor: pointer;
  white-space: nowrap;
}

.grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.card {
  background: #fff;
  border: 1px solid rgba(90, 150, 225, 0.14);
  border-radius: 12px;
  padding: 22px;
}

.card-title {
  display: flex;
  align-items: center;
  gap: 9px;
  color: #2f7cf6;
}

.card-title h2 {
  margin: 0;
  font-size: 18px;
  color: #17324d;
}

dl {
  margin: 16px 0 0;
  display: flex;
  flex-direction: column;
  gap: 11px;
}

dl > div {
  display: flex;
  align-items: baseline;
  gap: 12px;
}

dt {
  flex: 0 0 88px;
  font-size: 12.5px;
  color: #8299b1;
}

dd {
  margin: 0;
  font-size: 13px;
  color: #24415f;
  line-height: 1.6;
  word-break: break-word;
}

.dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  margin-right: 4px;
  background: #f0a23a;
}

.dot.ok {
  background: #2cc077;
}

@media (max-width: 860px) {
  .page {
    padding: 16px;
  }

  .grid {
    grid-template-columns: 1fr;
  }

  .page-head {
    flex-direction: column;
  }
}
</style>
