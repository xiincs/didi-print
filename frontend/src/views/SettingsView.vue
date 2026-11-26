<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import AppIcon from '../components/AppIcon.vue';
import { api } from '../api/client';
import { useAppStore } from '../stores/app';
import type { WechatDetection } from '../types';
import { formatTime, printerStateText } from '../utils/format';

const store = useAppStore();

const selectedKeys = ref<string[]>([]);
const saving = ref(false);
const saved = ref(false);
const saveError = ref('');

const customPrompt = ref('');
const promptLoading = ref(true);
const promptSaving = ref(false);
const promptSaved = ref(false);
const promptError = ref('');

const sources = computed(() => store.wechatSessions?.sessions ?? []);

onMounted(async () => {
  void store.refreshStatus();
  await Promise.all([store.loadWechatSessions(), loadCustomPrompt()]);
  selectedKeys.value = [...store.acceptedSessions];
});

function selectAllSources(): void {
  selectedKeys.value = sources.value.map((session) => session.key);
}

function clearSources(): void {
  selectedKeys.value = [];
}

async function saveSources(): Promise<void> {
  if (saving.value) {
    return;
  }
  saving.value = true;
  saveError.value = '';
  try {
    await store.setAcceptedSessions(selectedKeys.value);
    selectedKeys.value = [...store.acceptedSessions];
    saved.value = true;
    window.setTimeout(() => {
      saved.value = false;
    }, 2000);
  } catch (error) {
    saveError.value = error instanceof Error ? error.message : String(error);
  } finally {
    saving.value = false;
  }
}

async function loadCustomPrompt(): Promise<void> {
  promptLoading.value = true;
  promptError.value = '';
  try {
    const data = await api.customPrompt();
    customPrompt.value = data.prompt;
  } catch (error) {
    promptError.value = error instanceof Error ? error.message : String(error);
  } finally {
    promptLoading.value = false;
  }
}

async function saveCustomPrompt(): Promise<void> {
  if (promptSaving.value || promptLoading.value) {
    return;
  }
  promptSaving.value = true;
  promptError.value = '';
  promptSaved.value = false;
  try {
    const data = await api.saveCustomPrompt(customPrompt.value);
    customPrompt.value = data.prompt;
    promptSaved.value = true;
    window.setTimeout(() => {
      promptSaved.value = false;
    }, 2000);
  } catch (error) {
    promptError.value = error instanceof Error ? error.message : String(error);
  } finally {
    promptSaving.value = false;
  }
}

const status = computed(() => store.system);
const capabilities = computed(() => store.system?.printer_capabilities ?? store.printer?.capabilities);

const wechatInfo = ref<WechatDetection | null>(null);
const wechatRescanning = ref(false);
const wechatRescanError = ref('');
const wechatDetection = computed<WechatDetection | null>(
  () => wechatInfo.value ?? status.value?.wechat ?? null,
);
const wechatNotes = computed(() => {
  const notes = wechatDetection.value?.notes ?? [];
  if (!wechatDetection.value?.available) {
    return notes;
  }
  return notes.filter(
    (note) => !note.startsWith('自动探测到') && !note.startsWith('未找到目录'),
  );
});

async function rescanWechat(): Promise<void> {
  if (wechatRescanning.value) {
    return;
  }
  wechatRescanning.value = true;
  wechatRescanError.value = '';
  try {
    wechatInfo.value = await api.rescanWechat();
    await store.refreshStatus();
    await store.loadFiles();
  } catch (error) {
    wechatRescanError.value = error instanceof Error ? error.message : String(error);
  } finally {
    wechatRescanning.value = false;
  }
}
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
          <button
            type="button"
            class="mini-button wechat-rescan"
            :disabled="wechatRescanning"
            @click="rescanWechat"
          >
            {{ wechatRescanning ? '检测中…' : '重新检测' }}
          </button>
        </div>
        <dl>
          <div>
            <dt>监听目录</dt>
            <dd>{{ wechatDetection?.available ? '已检测到' : '未检测到' }}</dd>
          </div>
          <div>
            <dt>账号目录</dt>
            <dd>{{ wechatDetection?.account_count ?? 0 }} 个</dd>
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
        <p v-if="wechatDetection?.roots.length" class="wechat-hint">
          正在监听：{{ wechatDetection.roots.join('；') }}
        </p>
        <p v-else class="wechat-hint warn">
          没有找到微信目录。请确认微信已在这台电脑登录；应用会自动重新检测，也可以点“重新检测”。
        </p>
        <p v-if="wechatRescanError" class="wechat-hint warn">{{ wechatRescanError }}</p>
        <p v-for="note in wechatNotes" :key="note" class="wechat-hint muted">{{ note }}</p>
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

    <section class="card prompt-card">
      <div class="card-title">
        <AppIcon name="spark" :size="20" />
        <h2>定制打印提示词</h2>
      </div>
      <p class="sources-help">
        这里的内容会附加到“定制打印”的系统提示词中，例如教材版本、年级、地区、题型或版式偏好；留空则使用默认规则。
      </p>
      <textarea
        v-model="customPrompt"
        rows="5"
        maxlength="4000"
        :disabled="promptLoading || promptSaving"
        placeholder="例如：使用人教版二年级上册教材；数学以两位数加减法为主；古诗注音用楷体。"
      ></textarea>
      <footer class="sources-foot">
        <button
          type="button"
          class="save-button"
          :disabled="promptLoading || promptSaving"
          @click="saveCustomPrompt"
        >
          {{ promptSaving ? '正在保存…' : '保存定制打印设置' }}
        </button>
        <span v-if="promptSaved" class="saved-hint">已保存</span>
        <span v-if="promptError" class="save-error">{{ promptError }}</span>
      </footer>
    </section>

    <section class="card sources-card">
      <div class="card-title">
        <AppIcon name="image" :size="20" />
        <h2>接收来源（微信图片）</h2>
      </div>
      <p class="sources-help">
        只显示勾选的群/人发来的图片；一个都不勾就显示全部。微信不提供群名，请按封面识别；学习群可以勾多个。文档不受影响。
      </p>

      <div v-if="sources.length" class="sources-tools">
        <button type="button" class="mini-button" @click="selectAllSources">全选</button>
        <button type="button" class="mini-button" @click="clearSources">清空</button>
        <span class="sources-count">已选 {{ selectedKeys.length }} 个</span>
      </div>

      <div v-if="sources.length" class="sources">
        <label v-for="(session, index) in sources" :key="session.key" class="source">
          <input v-model="selectedKeys" type="checkbox" :value="session.key" />
          <span class="source-cover">
            <img
              v-if="session.latest_file_id"
              :src="`/api/files/${session.latest_file_id}/thumbnail`"
              alt=""
              loading="lazy"
            />
            <AppIcon v-else name="image" :size="22" />
          </span>
          <span class="source-text">
            <strong>会话 {{ index + 1 }}</strong>
            <small>
              {{ session.image_count ? `${session.image_count} 张图片` : '暂时没有图片' }}
              <template v-if="session.latest_at"> · 最近 {{ formatTime(session.latest_at) }}</template>
            </small>
          </span>
        </label>
      </div>
      <p v-else class="sources-empty">还没有收到微信图片。收到后，这里会列出可以接收的群/人。</p>

      <footer class="sources-foot">
        <button type="button" class="save-button" :disabled="saving" @click="saveSources">
          {{ saving ? '正在保存…' : '保存接收名单' }}
        </button>
        <span v-if="saved" class="saved-hint">已保存</span>
        <span v-if="saveError" class="save-error">{{ saveError }}</span>
      </footer>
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

.sources-card,
.prompt-card {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.prompt-card textarea {
  width: 100%;
  min-height: 120px;
  resize: vertical;
  border: 1.5px solid #e0ebf7;
  border-radius: 8px;
  background: #fbfdff;
  padding: 10px 12px;
  font-family: inherit;
  font-size: 13.5px;
  line-height: 1.7;
  color: #1d3853;
  outline: none;
}

.prompt-card textarea:focus {
  border-color: #9fc8fb;
}

.prompt-card textarea:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.sources-help {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.7;
  color: #7089a3;
}

.sources-tools {
  display: flex;
  align-items: center;
  gap: 10px;
}

.mini-button {
  border: 1px solid #dce8f6;
  border-radius: 7px;
  padding: 4px 12px;
  background: #f7fbff;
  color: #4f7599;
  font-size: 12px;
  cursor: pointer;
}

.mini-button:hover {
  border-color: #b9d6fb;
  color: #2f7cf6;
}

.card-title .wechat-rescan {
  margin-left: auto;
  white-space: nowrap;
}

.card-title .wechat-rescan:disabled {
  color: #a9bccd;
  cursor: default;
}

.wechat-hint {
  margin: 12px 0 0;
  font-size: 12px;
  line-height: 1.7;
  color: #7089a3;
  word-break: break-all;
}

.wechat-hint.warn {
  color: #b36b1c;
}

.wechat-hint.muted {
  color: #8ba0b5;
}

.sources-count {
  font-size: 12px;
  color: #8299b1;
}

.sources {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 10px;
}

.source {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 10px;
  border: 1px solid #e3eefb;
  border-radius: 10px;
  background: #fbfdff;
  cursor: pointer;
}

.source:hover {
  border-color: #b9d6fb;
}

.source input {
  flex: none;
  width: 16px;
  height: 16px;
  accent-color: #2f7cf6;
}

.source-cover {
  flex: none;
  width: 46px;
  height: 46px;
  display: grid;
  place-items: center;
  border-radius: 7px;
  overflow: hidden;
  background: #eef5ff;
  color: #8aa2ba;
}

.source-cover img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.source-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.source-text strong {
  font-size: 13px;
  color: #24415f;
}

.source-text small {
  font-size: 11.5px;
  color: #8299b1;
}

.sources-empty {
  margin: 0;
  font-size: 13px;
  color: #93aac1;
}

.sources-foot {
  display: flex;
  align-items: center;
  gap: 12px;
}

.save-button {
  height: 38px;
  padding: 0 20px;
  border: none;
  border-radius: 8px;
  background: #2f7cf6;
  color: #fff;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}

.save-button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.saved-hint {
  font-size: 12.5px;
  color: #1f8f5f;
}

.save-error {
  font-size: 12.5px;
  color: #c0392b;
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
