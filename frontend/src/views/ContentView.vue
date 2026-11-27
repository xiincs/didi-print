<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue';
import AppIcon from '../components/AppIcon.vue';
import LoadingSpinner from '../components/LoadingSpinner.vue';
import PagePickerModal from '../components/PagePickerModal.vue';
import { api } from '../api/client';
import transferIcon from '../assets/proto/icon_transfer.png';
import { useAppStore } from '../stores/app';
import type { CustomChatResult, CustomDocument, PrintOptions } from '../types';
import { parsePageRange } from '../utils/pageRange';

interface ChatLine {
  role: 'user' | 'assistant';
  content: string;
}

const store = useAppStore();

const examples = [
  '打印《静夜思》注音版',
  '20 道 100 以内加减法',
  '打印一张田字格',
  '把这段文字加上拼音：春天来了',
];

const messages = ref<ChatLine[]>([]);
const input = ref('');
const inputEl = ref<HTMLTextAreaElement | null>(null);
const generating = ref(false);
const error = ref('');
const chatLog = ref<HTMLElement | null>(null);
const maxInputLength = 2000;

const document = ref<CustomDocument | null>(null);
const renderId = ref('');
const previewUrl = ref('');
const warnings = ref<string[]>([]);

// 文件传输助手纯文本：只允许电脑本机页面触发桌面自动化。
const showWechatConfirm = ref(false);
const capturingWechat = ref(false);
const captureSeconds = ref(0);
let captureTimer: number | null = null;
const wechatError = ref('');
const wechatText = ref('');
const wechatCharCount = ref(0);
const showWechatTextBody = ref(false);

const canReadWechat = computed(() => {
  const host = window.location.hostname;
  return (
    Boolean(window.didiDesktop) || host === '127.0.0.1' || host === 'localhost'
  );
});
const wechatSnippet = computed(() => {
  const text = wechatText.value;
  return text.length <= 180 ? text : `${text.slice(0, 180)}…`;
});

const printOptions = ref<PrintOptions>({
  paper: 'A4',
  color: 'mono',
  duplex: 'simplex',
  copies: 1,
  fit: 'fit',
  orientation: 'portrait',
});
const printing = ref(false);
const printMessage = ref('');
const printError = ref('');
const pagePickerOpen = ref(false);

const pageRange = computed<string | null>({
  get: () => printOptions.value.page_range ?? null,
  set: (value) => {
    printOptions.value = {
      ...printOptions.value,
      page_range: value?.trim() ? value.trim() : null,
    };
  },
});

const reverseOrder = computed<boolean>({
  get: () => Boolean(printOptions.value.reverse_order),
  set: (value) => {
    printOptions.value = { ...printOptions.value, reverse_order: value };
  },
});

const hasPageRange = computed(() => Boolean(printOptions.value.page_range?.trim()));

const pageSelectionLabel = computed(() => {
  if (!hasPageRange.value) {
    return '点击选择页码';
  }
  const parsed = parsePageRange(printOptions.value.page_range ?? '', null);
  return parsed.error || !parsed.pages.length
    ? '已设置页码'
    : `已选 ${parsed.pages.length} 页`;
});

const pageSelectionTitle = computed(() => {
  const base = hasPageRange.value
    ? printOptions.value.page_range ?? ''
    : '默认打印全部页';
  return reverseOrder.value ? `${base}（倒序打印）` : base;
});

const previewSrc = computed(() =>
  renderId.value ? `${previewUrl.value}?v=${renderId.value}` : '',
);
const canPrint = computed(
  () =>
    Boolean(renderId.value) &&
    !generating.value &&
    !printing.value &&
    !capturingWechat.value,
);

onMounted(() => {
  void store.refreshStatus();
});

function describeError(value: unknown): string {
  return value instanceof Error ? value.message : String(value);
}

async function scrollToBottom(): Promise<void> {
  await nextTick();
  if (chatLog.value) {
    chatLog.value.scrollTop = chatLog.value.scrollHeight;
  }
}

async function send(text?: string): Promise<void> {
  const message = (text ?? input.value).trim();
  if (!message || generating.value) {
    return;
  }
  input.value = '';
  error.value = '';
  printMessage.value = '';
  printError.value = '';
  messages.value.push({ role: 'user', content: message });
  generating.value = true;
  await scrollToBottom();
  try {
    const result: CustomChatResult = await api.customChat(message, document.value);
    document.value = result.document;
    renderId.value = result.render_id;
    previewUrl.value = result.preview_url;
    warnings.value = result.warnings;
    printOptions.value = {
      ...printOptions.value,
      paper: result.document.paper,
      orientation: result.document.orientation,
      // 新文档页数会变，旧的页码选择不再适用。
      page_range: null,
      reverse_order: false,
    };
    if (result.wechat_text) {
      wechatText.value = result.wechat_text;
      wechatCharCount.value = result.wechat_char_count ?? result.wechat_text.length;
      showWechatTextBody.value = false;
    }
    messages.value.push({
      role: 'assistant',
      content: result.reply || '已更新文档，请在右侧预览。',
    });
  } catch (value) {
    error.value = describeError(value);
  } finally {
    generating.value = false;
    await scrollToBottom();
  }
}

function restart(): void {
  messages.value = [];
  document.value = null;
  renderId.value = '';
  previewUrl.value = '';
  warnings.value = [];
  error.value = '';
  printMessage.value = '';
  printError.value = '';
  input.value = '';
  wechatText.value = '';
  wechatCharCount.value = 0;
  showWechatTextBody.value = false;
  wechatError.value = '';
  showWechatConfirm.value = false;
  pagePickerOpen.value = false;
  printOptions.value = {
    ...printOptions.value,
    page_range: null,
    reverse_order: false,
  };
}

function openWechatConfirm(): void {
  if (generating.value || capturingWechat.value) {
    return;
  }
  wechatError.value = '';
  showWechatConfirm.value = true;
}

function closeWechatConfirm(): void {
  if (capturingWechat.value) {
    return;
  }
  showWechatConfirm.value = false;
  wechatError.value = '';
}

async function captureWechat(): Promise<void> {
  if (capturingWechat.value) {
    return;
  }
  capturingWechat.value = true;
  wechatError.value = '';
  error.value = '';
  printMessage.value = '';
  printError.value = '';
  store.wechatProgress = '正在启动 AI…';
  captureSeconds.value = 0;
  if (captureTimer !== null) {
    window.clearInterval(captureTimer);
  }
  captureTimer = window.setInterval(() => {
    captureSeconds.value += 1;
  }, 1000);
  try {
    const result = await api.captureWechatText();
    document.value = result.document;
    renderId.value = result.render_id;
    previewUrl.value = result.preview_url;
    warnings.value = result.warnings;
    printOptions.value = {
      ...printOptions.value,
      paper: result.document.paper,
      orientation: result.document.orientation,
      page_range: null,
      reverse_order: false,
    };
    wechatText.value = result.text;
    wechatCharCount.value = result.char_count;
    showWechatTextBody.value = false;
    messages.value.push({
      role: 'assistant',
      content: `已读取文件传输助手最后一条（${result.char_count} 字），请预览；满意后点“打印这份”。`,
    });
    showWechatConfirm.value = false;
    await scrollToBottom();
  } catch (value) {
    wechatError.value = describeError(value);
  } finally {
    capturingWechat.value = false;
    store.wechatProgress = '';
    if (captureTimer !== null) {
      window.clearInterval(captureTimer);
      captureTimer = null;
    }
  }
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    void send();
  }
}

async function readClipboardText(): Promise<string> {
  if (window.didiDesktop?.readClipboardText) {
    return window.didiDesktop.readClipboardText();
  }
  return navigator.clipboard.readText();
}

function insertInputText(text: string): void {
  const el = inputEl.value;
  const current = input.value;
  const start = el?.selectionStart ?? current.length;
  const end = el?.selectionEnd ?? current.length;
  const merged = current.slice(0, start) + text + current.slice(end);
  input.value = merged.slice(0, maxInputLength);
  if (merged.length > maxInputLength) {
    error.value = `内容较长，只保留了前 ${maxInputLength} 个字。`;
  }
  void nextTick(() => {
    if (el) {
      el.focus();
      const cursor = Math.min(start + text.length, input.value.length);
      el.setSelectionRange(cursor, cursor);
    }
  });
}

async function pasteToInput(): Promise<void> {
  if (generating.value) {
    return;
  }
  error.value = '';
  try {
    const text = await readClipboardText();
    if (!text.trim()) {
      error.value = '剪贴板里没有文字，请先复制要打印的内容。';
      return;
    }
    insertInputText(text);
  } catch (value) {
    error.value = `读取剪贴板失败：${describeError(value)}`;
  }
}

function clearInput(): void {
  if (generating.value) {
    return;
  }
  input.value = '';
  error.value = '';
  inputEl.value?.focus();
}

function changeCopies(delta: number): void {
  const next = Math.min(99, Math.max(1, printOptions.value.copies + delta));
  printOptions.value = { ...printOptions.value, copies: next };
}

async function printIt(): Promise<void> {
  if (!renderId.value || printing.value) {
    return;
  }
  printing.value = true;
  printMessage.value = '';
  printError.value = '';
  try {
    const job = await api.printRender(renderId.value, printOptions.value);
    if (job.status === 'failed') {
      printError.value = job.error || '打印失败，请检查打印机后重试。';
    } else if (job.status !== 'submitted') {
      printMessage.value = `打印任务状态：${job.status}。`;
    }
    await Promise.allSettled([store.refreshStatus(), store.loadJobs()]);
  } catch (value) {
    printError.value = describeError(value);
  } finally {
    printing.value = false;
  }
}
</script>

<template>
  <div class="content-page">
    <header class="page-head">
      <div>
        <p class="eyebrow">定制打印</p>
        <h1>想打印什么？直接告诉它</h1>
        <p class="sub">AI 会生成内容并排版；先在右侧预览，满意后再打印。</p>
      </div>
      <span class="privacy-pill">
        <AppIcon name="spark" :size="15" />
        生成前可继续对话修改
      </span>
    </header>

    <section class="content-grid">
      <div class="panel chat-panel">
        <header class="panel-head">
          <div class="panel-title">
            <span class="step">1</span>
            <h2>描述内容</h2>
          </div>
          <div class="panel-head-actions">
            <button type="button" class="ghost-button" :disabled="generating" @click="restart">
              重新开始
            </button>
          </div>
        </header>

        <div ref="chatLog" class="chat-log">
          <div v-if="!messages.length" class="welcome">
            <AppIcon name="bulb" :size="38" />
            <p>古诗、口算题、田字格、单词表、课程表、请假条……都可以直接说。</p>
            <button
              v-if="canReadWechat"
              type="button"
              class="wechat-cta"
              :disabled="generating || capturingWechat"
              @click="openWechatConfirm"
            >
              <span class="wechat-cta-icon">
                <img :src="transferIcon" alt="" />
              </span>
              <span class="wechat-cta-text">
                <strong>获取文件传输助手内容</strong>
                <small>老师只发文字时：先在手机微信转发到“文件传输助手”</small>
              </span>
            </button>
            <div class="examples">
              <button v-for="example in examples" :key="example" type="button" class="example-chip"
                @click="send(example)">
                {{ example }}
              </button>
            </div>
          </div>

          <div v-for="(line, index) in messages" :key="index" class="chat-line" :class="line.role">
            <span v-if="line.role === 'assistant'" class="avatar">
              <AppIcon name="spark" :size="16" />
            </span>
            <p class="bubble">{{ line.content }}</p>
          </div>

          <div v-if="generating" class="chat-line assistant">
            <span class="avatar">
              <AppIcon name="spark" :size="16" />
            </span>
            <p class="bubble typing">
              <LoadingSpinner :size="14" label="正在生成文档" />
              正在生成文档…
            </p>
          </div>
        </div>

        <p v-if="error" class="error">{{ error }}</p>

        <section v-if="wechatText" class="wechat-source">
          <header class="wechat-source-head">
            <div class="wechat-source-title">
              <AppIcon name="file" :size="15" />
              <strong>文件传输助手 · 最后一条</strong>
              <span class="wechat-source-count">{{ wechatCharCount }} 字</span>
            </div>
            <button
              type="button"
              class="link-button"
              @click="showWechatTextBody = !showWechatTextBody"
            >
              {{ showWechatTextBody ? '收起原文' : '查看原文' }}
            </button>
          </header>
          <p v-if="!showWechatTextBody" class="wechat-source-snippet">{{ wechatSnippet }}</p>
          <pre v-else class="wechat-source-body">{{ wechatText }}</pre>
        </section>

        <div class="composer">
          <textarea ref="inputEl" v-model="input" rows="2" :maxlength="maxInputLength"
            placeholder="说说你想打印什么…" :disabled="generating" @keydown="onKeydown"></textarea>
          <div class="composer-actions">
            <div class="composer-tools">
              <button type="button" class="tool-button" :disabled="generating" @click="pasteToInput">
                粘贴
              </button>
              <button type="button" class="tool-button" :disabled="generating || !input" @click="clearInput">
                清空
              </button>
            </div>
            <button type="button" class="send-button" :disabled="generating || !input.trim()" @click="send()">
              <LoadingSpinner v-if="generating" :size="16" label="正在生成" />
              {{ generating ? '生成中…' : '发送' }}
            </button>
          </div>
        </div>
      </div>

      <div class="panel preview-panel">
        <header class="preview-head">
          <div>
            <div class="panel-title">
              <span class="step">2</span>
              <h2>预览与打印</h2>
            </div>
            <p class="preview-title">
              {{ document ? document.title : '还没有生成文档' }}
            </p>
          </div>
          <span v-if="renderId" class="pill">
            {{ document?.paper || 'A4' }} ·
            {{ document?.orientation === 'landscape' ? '横向' : '纵向' }}
          </span>
        </header>

        <div class="preview-frame">
          <iframe v-if="renderId && !generating" :src="previewSrc" title="文档预览"></iframe>
          <div v-else class="preview-empty">
            <LoadingSpinner v-if="generating" :size="32" label="正在生成预览" />
            <AppIcon v-else name="file" :size="46" />
            <p>{{ generating ? '正在生成预览…' : '在左侧描述要打印的内容' }}</p>
          </div>
        </div>

        <p v-for="warning in warnings" :key="warning" class="warning">{{ warning }}</p>

        <div class="print-row">
          <label class="field">
            <span>份数</span>
            <div class="stepper">
              <button type="button" aria-label="减少份数" @click="changeCopies(-1)">−</button>
              <strong>{{ printOptions.copies }}</strong>
              <button type="button" aria-label="增加份数" @click="changeCopies(1)">＋</button>
            </div>
          </label>

          <label class="field">
            <span>页面缩放</span>
            <select v-model="printOptions.fit">
              <option value="fit">适合纸张</option>
              <option value="actual">实际大小</option>
            </select>
          </label>

          <div class="field">
            <span>页码选择</span>
            <button
              type="button"
              class="page-picker-button"
              :title="pageSelectionTitle"
              :disabled="!renderId || generating"
              @click="pagePickerOpen = true"
            >
              <AppIcon name="pages" :size="15" />
              <span class="page-picker-text">{{ pageSelectionLabel }}</span>
              <span
                class="page-picker-badge"
                :class="{ muted: hasPageRange && !reverseOrder }"
              >
                {{ reverseOrder ? '倒序' : hasPageRange ? '修改' : '全部' }}
              </span>
            </button>
          </div>

          <button type="button" class="print-button" :disabled="!canPrint" @click="printIt">
            <LoadingSpinner v-if="printing" :size="18" label="正在提交打印" />
            <AppIcon v-else name="printer" :size="20" />
            {{ printing ? '正在提交…' : '打印这份' }}
          </button>
        </div>

        <p v-if="printMessage" class="success">{{ printMessage }}</p>
        <p v-if="printError" class="error">{{ printError }}</p>
      </div>
    </section>

    <Teleport to="body">
      <div v-if="showWechatConfirm" class="wechat-overlay" @click.self="closeWechatConfirm">
        <div
          class="wechat-dialog"
          role="dialog"
          aria-modal="true"
          aria-labelledby="wechat-dialog-title"
        >
          <h2 id="wechat-dialog-title">从文件传输助手读取最后一条文字</h2>
          <p class="wechat-dialog-emphasis">
            只读取「文件传输助手」的<strong>最后一条</strong>消息，更早的消息不会被读取。
          </p>
          <ol>
            <li>
              点“开始读取”后，内置 AI 会自己看屏幕、决定每一步操作：
              恢复或打开电脑微信、进入「文件传输助手」、定位最后一条并复制。
            </li>
            <li>
              如果微信停在登录页，请先用手机扫码登录；登录后 AI 会继续。
            </li>
            <li>确认老师发的文字是<strong>最后一条</strong>；多条请合并成一条或分次获取。</li>
            <li>
              读取期间不要动鼠标和键盘；AI 可能需要 1–3 分钟。
              开始后屏幕边缘会出现蓝色光效，表示电脑正在被 AI 接管。
            </li>
          </ol>
          <p class="wechat-dialog-tip">
            只复制最后一条，不发送、不修改、不删除任何消息。
          </p>
          <p v-if="capturingWechat" class="wechat-progress">
            <span class="wechat-progress-dot"></span>
            <span class="wechat-progress-text">
              {{ store.wechatProgress || 'AI 正在操作电脑…' }}
            </span>
            <span class="wechat-progress-timer">已等待 {{ captureSeconds }} 秒</span>
          </p>
          <p v-if="wechatError" class="error">{{ wechatError }}</p>
          <div class="wechat-dialog-actions">
            <button
              type="button"
              class="ghost-button"
              :disabled="capturingWechat"
              @click="closeWechatConfirm"
            >
              取消
            </button>
            <button
              type="button"
              class="wechat-start"
              :disabled="capturingWechat"
              @click="captureWechat"
            >
              <LoadingSpinner v-if="capturingWechat" :size="16" label="正在读取" />
              {{ capturingWechat ? '正在读取…（请勿操作）' : '开始读取' }}
            </button>
          </div>
        </div>
      </div>
    </Teleport>

    <PagePickerModal
      v-model="pageRange"
      v-model:reverse="reverseOrder"
      :open="pagePickerOpen"
      :render-id="renderId"
      :title="document?.title"
      @close="pagePickerOpen = false"
    />
  </div>
</template>

<style scoped>
.content-page {
  height: 100%;
  min-height: 0;
  max-width: 1380px;
  margin: 0 auto;
  padding: 16px 24px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.page-head {
  flex: 0 0 auto;
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
}

.eyebrow {
  margin: 0 0 6px;
  font-size: 12px;
  letter-spacing: 0.2em;
  color: #4a80c0;
  font-weight: 600;
}

.page-head h1 {
  margin: 0;
  font-size: 26px;
  color: #143253;
}

.sub {
  margin: 6px 0 0;
  color: #6b859e;
  font-size: 13px;
}

.privacy-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 7px 12px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.78);
  border: 1px solid #e0ebf7;
  color: #5b7fa6;
  font-size: 12px;
  white-space: nowrap;
}

.content-grid {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(340px, 0.85fr) minmax(0, 1.15fr);
  gap: 16px;
}

.panel {
  min-height: 0;
  background: rgba(255, 255, 255, 0.9);
  border: 1px solid rgba(90, 150, 225, 0.14);
  border-radius: 12px;
  padding: 18px;
}

.chat-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.panel-head,
.preview-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.panel-title {
  display: flex;
  align-items: center;
  gap: 10px;
}

.panel-title h2 {
  margin: 0;
  font-size: 17px;
  color: #17324d;
}

.step {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: #eaf3ff;
  color: #2f7cf6;
  font-weight: 700;
  font-size: 13px;
}

.ghost-button {
  border: 1px solid #dfeafa;
  background: #fff;
  color: #3f6f9f;
  border-radius: 7px;
  padding: 7px 12px;
  font-size: 12px;
  cursor: pointer;
}

.ghost-button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.panel-head-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 8px;
}

.wechat-cta {
  display: flex;
  align-items: center;
  gap: 11px;
  width: 100%;
  max-width: 420px;
  padding: 11px 14px;
  border: 1.5px solid #b9d6fb;
  border-radius: 10px;
  background: linear-gradient(180deg, #f7fbff 0%, #eef5ff 100%);
  text-align: left;
  cursor: pointer;
}

.wechat-cta:hover:not(:disabled) {
  border-color: #7fb5f8;
  background: #eaf3ff;
}

.wechat-cta:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.wechat-cta-icon {
  flex: 0 0 auto;
  width: 34px;
  height: 34px;
  border-radius: 9px;
  overflow: hidden;
}

.wechat-cta-icon img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.wechat-cta-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.wechat-cta-text strong {
  font-size: 13.5px;
  color: #1d4f85;
}

.wechat-cta-text small {
  font-size: 11.5px;
  color: #6d8cab;
  line-height: 1.5;
}

.wechat-source {
  border: 1px solid #dbe9f8;
  border-radius: 9px;
  background: #fbfdff;
  padding: 10px 12px;
}

.wechat-source-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.wechat-source-title {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  color: #2f6da5;
  font-size: 12.5px;
}

.wechat-source-title strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.wechat-source-count {
  flex: 0 0 auto;
  padding: 2px 7px;
  border-radius: 5px;
  background: #eef5ff;
  color: #5b7fa6;
  font-size: 11px;
}

.link-button {
  border: none;
  background: none;
  padding: 0;
  color: #2f7cf6;
  font-size: 12px;
  cursor: pointer;
}

.link-button:hover {
  text-decoration: underline;
}

.wechat-source-snippet {
  margin: 7px 0 0;
  color: #5d7890;
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}

.wechat-source-body {
  margin: 8px 0 0;
  max-height: 220px;
  overflow-y: auto;
  padding: 9px 11px;
  border-radius: 7px;
  background: #f4f9ff;
  color: #244663;
  font-family: inherit;
  font-size: 12.5px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
}

.wechat-overlay {
  position: fixed;
  inset: 0;
  z-index: 1000;
  display: grid;
  place-items: center;
  padding: 20px;
  background: rgba(15, 38, 66, 0.45);
  backdrop-filter: blur(2px);
}

.wechat-dialog {
  width: min(520px, 100%);
  max-height: calc(100vh - 40px);
  overflow-y: auto;
  border-radius: 14px;
  background: #fff;
  padding: 24px 26px;
  box-shadow: 0 20px 60px rgba(12, 44, 84, 0.28);
}

.wechat-dialog h2 {
  margin: 0 0 12px;
  font-size: 19px;
  color: #143253;
}

.wechat-dialog-emphasis {
  margin: 0 0 12px;
  padding: 9px 12px;
  border: 1px solid #f2d9a8;
  border-radius: 8px;
  background: #fff8e8;
  color: #8a5a12;
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.6;
}

.wechat-dialog-emphasis strong {
  color: #c4541c;
}

.wechat-dialog ol {
  margin: 0;
  padding-left: 20px;
  color: #3d5b75;
  font-size: 13.5px;
  line-height: 1.9;
}

.wechat-dialog-tip {
  margin: 12px 0 0;
  color: #7d98b4;
  font-size: 12px;
  line-height: 1.6;
}

.wechat-dialog .error {
  margin-top: 10px;
}

.wechat-progress {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 12px 0 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: #eef5fc;
  color: #2f5f8f;
  font-size: 12.5px;
}

.wechat-progress-dot {
  flex: 0 0 auto;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #3b82c4;
  animation: wechat-pulse 1.1s ease-in-out infinite;
}

.wechat-progress-text {
  flex: 1 1 auto;
  min-width: 0;
}

.wechat-progress-timer {
  flex: 0 0 auto;
  color: #7d98b4;
  font-variant-numeric: tabular-nums;
}

@keyframes wechat-pulse {
  0%,
  100% {
    opacity: 0.35;
    transform: scale(0.85);
  }
  50% {
    opacity: 1;
    transform: scale(1);
  }
}

.wechat-dialog-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 18px;
}

.wechat-start {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  min-width: 120px;
  height: 40px;
  padding: 0 18px;
  border: none;
  border-radius: 8px;
  background: #2f7cf6;
  color: #fff;
  font-size: 13.5px;
  font-weight: 600;
  cursor: pointer;
}

.wechat-start:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.chat-log {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-right: 4px;
}

.welcome {
  flex: 1;
  display: grid;
  place-items: center;
  align-content: center;
  gap: 10px;
  text-align: center;
  color: #7d98b4;
  border: 1.5px dashed #dbe9f8;
  border-radius: 10px;
  padding: 20px;
}

.welcome p {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
  max-width: 320px;
}

.examples {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
  margin-top: 4px;
}

.example-chip {
  border: 1px solid #dbe9f8;
  background: #f7fbff;
  color: #53718f;
  border-radius: 6px;
  padding: 7px 12px;
  font-size: 12px;
  cursor: pointer;
}

.example-chip:hover {
  border-color: #b9d6fb;
  color: #2f7cf6;
}

.chat-line {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}

.chat-line.user {
  justify-content: flex-end;
}

.avatar {
  flex: 0 0 auto;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  color: #fff;
  background: #3b86f7;
  margin-top: 2px;
}

.bubble {
  margin: 0;
  max-width: 82%;
  padding: 10px 13px;
  border-radius: 8px;
  font-size: 13.5px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
}

.chat-line.user .bubble {
  background: #2f7cf6;
  color: #fff;
  border-bottom-right-radius: 4px;
}

.chat-line.assistant .bubble {
  background: #f4f9ff;
  color: #244663;
  border-bottom-left-radius: 4px;
}

.bubble.typing {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: #7d98b4;
  font-style: italic;
}

.composer {
  display: flex;
  gap: 10px;
  align-items: flex-end;
}

.composer-actions {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.composer-tools {
  display: flex;
  gap: 8px;
}

.tool-button {
  flex: 1 1 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  height: 36px;
  padding: 0 10px;
  border: 1.5px solid #b9d6fb;
  border-radius: 8px;
  background: #fff;
  color: #2f7cf6;
  font-size: 13.5px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
}

.tool-button:hover:not(:disabled) {
  background: #eef5ff;
  border-color: #9fc8fb;
}

.tool-button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.composer textarea {
  flex: 1;
  min-width: 0;
  min-height: 52px;
  max-height: 120px;
  border: 1.5px solid #e0ebf7;
  border-radius: 8px;
  background: #fbfdff;
  padding: 10px 12px;
  font-size: 13.5px;
  line-height: 1.6;
  color: #1d3853;
  outline: none;
  resize: none;
}

.composer textarea:focus {
  border-color: #9fc8fb;
}

.send-button {
  flex: 0 0 auto;
  width: 100%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 7px;
  height: 46px;
  min-width: 86px;
  border: none;
  border-radius: 8px;
  background: #2f7cf6;
  color: #fff;
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
}

.send-button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.preview-panel {
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow-y: auto;
}

.preview-title {
  margin: 4px 0 0 36px;
  font-size: 12.5px;
  color: #7c93ac;
}

.pill {
  padding: 4px 10px;
  border-radius: 6px;
  background: #eef5ff;
  color: #2f7cf6;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}

.preview-frame {
  flex: 1 1 auto;
  min-height: 260px;
  border-radius: 8px;
  overflow: hidden;
  background: #f3f8ff;
  border: 1px solid #e4eef9;
  display: flex;
}

.preview-frame iframe {
  width: 100%;
  height: 100%;
  min-height: 260px;
  border: none;
  background: #fff;
}

.preview-empty {
  flex: 1;
  display: grid;
  place-items: center;
  align-content: center;
  gap: 10px;
  color: #93aac1;
  text-align: center;
}

.preview-empty p {
  margin: 0;
  font-size: 13px;
}

.print-row {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 12px;
  padding-top: 12px;
  border-top: 1px dashed #e4eef9;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
  color: #7089a3;
}

.field select {
  height: 38px;
  border: 1.5px solid #e0ebf7;
  border-radius: 7px;
  background: #fbfdff;
  padding: 0 10px;
  color: #1d3853;
  font-size: 13px;
  outline: none;
}

.field select:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.page-picker-button {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 38px;
  min-width: 168px;
  max-width: 230px;
  padding: 0 10px;
  border: 1.5px solid #e0ebf7;
  border-radius: 7px;
  background: #fbfdff;
  color: #1d3853;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
}

.page-picker-button:hover:not(:disabled) {
  border-color: #9fc8fb;
  background: #f5faff;
}

.page-picker-button:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.page-picker-button > svg {
  flex: none;
  color: #2f7cf6;
}

.page-picker-text {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.page-picker-badge {
  flex: none;
  padding: 2px 7px;
  border-radius: 999px;
  background: #eef5ff;
  color: #2f7cf6;
  font-size: 11px;
  font-weight: 600;
}

.page-picker-badge.muted {
  background: #f2f6fb;
  color: #7f97b0;
}

.stepper {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 38px;
  padding: 0 5px;
  border: 1.5px solid #e0ebf7;
  border-radius: 7px;
  background: #fbfdff;
}

.stepper button {
  width: 26px;
  height: 26px;
  border: none;
  border-radius: 6px;
  background: #eef5ff;
  color: #2f7cf6;
  font-size: 16px;
  cursor: pointer;
}

.stepper strong {
  min-width: 22px;
  text-align: center;
  font-size: 14px;
  color: #17324d;
}

.print-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 44px;
  padding: 0 24px;
  margin-left: auto;
  border: none;
  border-radius: 8px;
  background: #22b573;
  color: #fff;
  font-size: 15px;
  font-weight: 700;
  cursor: pointer;
}

.print-button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.success {
  margin: 0;
  font-size: 12.5px;
  color: #1f8a58;
}

.error {
  margin: 0;
  font-size: 12.5px;
  color: #c0392b;
  line-height: 1.6;
}

.warning {
  margin: 0;
  font-size: 12px;
  color: #b17a27;
  line-height: 1.6;
}

@media (max-width: 980px) {
  .content-page {
    height: auto;
    padding: 16px;
  }

  .page-head {
    flex-direction: column;
    align-items: flex-start;
  }

  .panel-head-actions {
    width: 100%;
    justify-content: flex-start;
  }

  .wechat-cta {
    max-width: none;
  }

  .content-grid {
    grid-template-columns: 1fr;
  }

  .chat-log {
    max-height: 420px;
  }

  .preview-frame,
  .preview-frame iframe {
    min-height: 420px;
  }
}
</style>
