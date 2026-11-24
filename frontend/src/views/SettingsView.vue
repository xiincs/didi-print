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
const isDesktop = Boolean(window.didiDesktop);
const capabilities = computed(() => store.system?.printer_capabilities ?? store.printer?.capabilities);
const capabilityText = computed(() => {
  const caps = capabilities.value;
  if (!caps) {
    return '读取中…';
  }
  if (caps.source === 'unknown') {
    return '驱动暂不支持能力探测';
  }
  const color = caps.supports_color === null ? '未知' : caps.supports_color ? '支持彩色' : '仅黑白';
  const duplex =
    caps.supports_duplex === null ? '双面未知' : caps.supports_duplex ? '支持自动双面' : '仅单面';
  return `${color} · ${duplex} · ${caps.papers.join('/')}`;
});
</script>

<template>
  <div class="page">
    <header class="page-head">
      <div>
        <p class="eyebrow">设置与状态</p>
        <h1>这台打印助手</h1>
        <p class="sub">这里显示当前运行状态。修改配置请编辑 backend/config.yaml 后重启服务。</p>
      </div>
      <button type="button" class="ghost-button" @click="store.refreshStatus()">
        <AppIcon name="settings" :size="18" />
        刷新状态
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
          <div>
            <dt>打印后端</dt>
            <dd>{{ status?.printer.backend === 'mock' ? '模拟打印（开发）' : 'Windows 打印' }}</dd>
          </div>
        </dl>
        <p v-if="status?.printer.message" class="note">{{ status.printer.message }}</p>
      </article>

      <article class="card">
        <div class="card-title">
          <AppIcon name="spark" :size="20" />
          <h2>对话与联网</h2>
        </div>
        <dl>
          <div>
            <dt>模型</dt>
            <dd>{{ status?.agent.model || 'deepseek-flash' }}</dd>
          </div>
          <div>
            <dt>联网理解</dt>
            <dd>{{ status?.agent.llm_ready ? '已启用' : '仅规则指令' }}</dd>
          </div>
          <div>
            <dt>API Key</dt>
            <dd>{{ status?.agent.api_key_present ? '已配置（本机）' : '未配置' }}</dd>
          </div>
          <div>
            <dt>古诗搜索</dt>
            <dd>{{ status?.agent.llm_ready ? '可用' : '需要 DeepSeek 密钥' }}</dd>
          </div>
        </dl>
        <p class="note">
          作业文件不会上传云端；古诗请求只发送标题等必要文本。未配置密钥时，“打印”“取消”“状态”等按钮和指令仍然可用。
        </p>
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
            <dd>{{ status?.watcher_running ? '运行中' : '未启动（骨架阶段）' }}</dd>
          </div>
          <div>
            <dt>待打印</dt>
            <dd>{{ status?.pending_files ?? store.pendingFiles.length }} 个</dd>
          </div>
        </dl>
        <ul v-if="status?.wechat.notes.length" class="notes">
          <li v-for="item in status.wechat.notes" :key="item">{{ item }}</li>
        </ul>
      </article>

      <article class="card">
        <div class="card-title">
          <AppIcon name="home" :size="20" />
          <h2>局域网与隐私</h2>
        </div>
        <dl>
          <div>
            <dt>访问范围</dt>
            <dd>{{ status?.lan_only ? '仅家庭局域网' : '允许其他网段' }}</dd>
          </div>
          <div>
            <dt>版本</dt>
            <dd>{{ status?.service.version || '0.1.0' }}</dd>
          </div>
          <div>
            <dt>桌面壳</dt>
            <dd>{{ isDesktop ? 'Electron' : '浏览器' }}</dd>
          </div>
          <div>
            <dt>手机访问</dt>
            <dd>同一 WiFi 下打开 http://电脑IP:8080</dd>
          </div>
        </dl>
        <p class="note">
          手机页面只能加书签，不能安装 PWA。不要让路由器把此端口映射到公网。
        </p>
      </article>
    </section>
  </div>
</template>

<style scoped>
.page {
  max-width: 1180px;
  margin: 0 auto;
  padding: 30px 28px;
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

.sub {
  margin: 8px 0 0;
  color: #6b859e;
  font-size: 13.5px;
}

.ghost-button {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  border: 1px solid #dfeafa;
  background: #fff;
  color: #3f6f9f;
  border-radius: 11px;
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
  border-radius: 20px;
  padding: 22px;
  box-shadow: 0 12px 28px rgba(32, 90, 170, 0.06);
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

.note {
  margin: 16px 0 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: #f6faff;
  color: #6c87a2;
  font-size: 12px;
  line-height: 1.7;
}

.notes {
  margin: 12px 0 0;
  padding-left: 18px;
  color: #8aa2ba;
  font-size: 12px;
  line-height: 1.7;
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
