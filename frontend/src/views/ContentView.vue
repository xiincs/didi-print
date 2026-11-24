<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue';
import AppIcon from '../components/AppIcon.vue';
import LoadingSpinner from '../components/LoadingSpinner.vue';
import { api } from '../api/client';
import { useAppStore } from '../stores/app';
import type { CustomChatResult, CustomDocument, PrintOptions } from '../types';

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
  '打印一张课程表',
  '打印一张请假条',
];

const messages = ref<ChatLine[]>([]);
const input = ref('');
const generating = ref(false);
const error = ref('');
const chatLog = ref<HTMLElement | null>(null);

const document = ref<CustomDocument | null>(null);
const renderId = ref('');
const previewUrl = ref('');
const warnings = ref<string[]>([]);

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

const previewSrc = computed(() =>
  renderId.value ? `${previewUrl.value}?v=${renderId.value}` : '',
);
const canPrint = computed(
  () => Boolean(renderId.value) && !generating.value && !printing.value,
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
    };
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
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    void send();
  }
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
    } else if (job.status === 'submitted') {
      printMessage.value = '已发送到打印机，请到打印机旁取纸。';
    } else {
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
        <p class="sub">Agent 会生成内容并排版；先在右侧预览，满意后再打印。</p>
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
          <button type="button" class="ghost-button" :disabled="generating" @click="restart">
            重新开始
          </button>
        </header>

        <div ref="chatLog" class="chat-log">
          <div v-if="!messages.length" class="welcome">
            <AppIcon name="bulb" :size="38" />
            <p>古诗、口算题、田字格、单词表、课程表、请假条……都可以直接说。</p>
            <div class="examples">
              <button
                v-for="example in examples"
                :key="example"
                type="button"
                class="example-chip"
                @click="send(example)"
              >
                {{ example }}
              </button>
            </div>
          </div>

          <div
            v-for="(line, index) in messages"
            :key="index"
            class="chat-line"
            :class="line.role"
          >
            <span v-if="line.role === 'assistant'" class="avatar">
              <AppIcon name="spark" :size="16" />
            </span>
            <p class="bubble">{{ line.content }}</p>
          </div>

          <div v-if="generating" class="chat-line assistant">
            <span class="avatar"><AppIcon name="spark" :size="16" /></span>
            <p class="bubble typing">
              <LoadingSpinner :size="14" label="正在生成文档" />
              正在生成文档…
            </p>
          </div>
        </div>

        <p v-if="error" class="error">{{ error }}</p>

        <div class="composer">
          <textarea
            v-model="input"
            rows="2"
            maxlength="2000"
            placeholder="例如：打印《静夜思》注音版；20 道 100 以内加减法；把这段文字加上拼音…"
            :disabled="generating"
            @keydown="onKeydown"
          ></textarea>
          <button
            type="button"
            class="send-button"
            :disabled="generating || !input.trim()"
            @click="send()"
          >
            <LoadingSpinner v-if="generating" :size="16" label="正在生成" />
            {{ generating ? '生成中…' : '发送' }}
          </button>
        </div>
        <p class="hint">
          继续发送“字大一点”“再加 10 道题”“拼音放下面”，可以继续完善当前文档。
        </p>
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

          <button
            type="button"
            class="print-button"
            :disabled="!canPrint"
            @click="printIt"
          >
            <LoadingSpinner v-if="printing" :size="18" label="正在提交打印" />
            <AppIcon v-else name="printer" :size="20" />
            {{ printing ? '正在提交…' : '打印这份' }}
          </button>
        </div>

        <p v-if="printMessage" class="success">{{ printMessage }}</p>
        <p v-if="printError" class="error">{{ printError }}</p>
      </div>
    </section>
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

.hint {
  margin: 0;
  font-size: 12px;
  color: #93a8bd;
  line-height: 1.6;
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
