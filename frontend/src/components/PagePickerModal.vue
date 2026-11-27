<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { api } from '../api/client';
import type { FileItem } from '../types';
import { formatPageRange, parsePageRange } from '../utils/pageRange';
import AppIcon from './AppIcon.vue';
import LoadingSpinner from './LoadingSpinner.vue';

const props = defineProps<{
  open: boolean;
  file?: FileItem | null;
  // 定制打印等没有入库文件时，用预览稿 id 读取页数和缩略图。
  renderId?: string | null;
  title?: string;
}>();

const pageRange = defineModel<string | null>({ required: true });
const reverseOrder = defineModel<boolean>('reverse', { default: false });
const emit = defineEmits<{ close: [] }>();

const THUMB_WIDTH = 360;

const pageCount = ref(0);
const countLoading = ref(false);
const countError = ref('');
const selected = ref<number[]>([]);
const reverse = ref(false);
const text = ref('');
const textError = ref('');
const failedPages = ref<number[]>([]);
const loadedPages = ref<number[]>([]);
const gridRef = ref<HTMLElement | null>(null);
const slowLoading = ref(false);

const failedSet = computed(() => new Set(failedPages.value));
const loadedSet = computed(() => new Set(loadedPages.value));
const selectedSet = computed(() => new Set(selected.value));
const total = computed(() => (pageCount.value > 0 ? pageCount.value : null));
const allPages = computed(() =>
  Array.from({ length: pageCount.value }, (_, index) => index + 1),
);
const allSelected = computed(
  () => pageCount.value > 0 && selected.value.length === pageCount.value,
);
const selectionCount = computed(() =>
  allSelected.value ? pageCount.value : selected.value.length,
);

let requestSeq = 0;
let touched = false;
let previousOverflow = '';
let listening = false;
let scrollResetDone = false;
let slowLoadingTimer: number | null = null;

function clearSlowLoadingTimer(): void {
  if (slowLoadingTimer !== null) {
    window.clearTimeout(slowLoadingTimer);
    slowLoadingTimer = null;
  }
  slowLoading.value = false;
}

function startSlowLoadingTimer(): void {
  clearSlowLoadingTimer();
  slowLoadingTimer = window.setTimeout(() => {
    slowLoadingTimer = null;
    slowLoading.value = true;
  }, 250);
}

async function resetGridScrollOnce(): Promise<void> {
  if (scrollResetDone) {
    return;
  }
  scrollResetDone = true;
  await nextTick();
  if (gridRef.value) {
    gridRef.value.scrollTop = 0;
  }
}

function applyStoredRange(): void {
  const raw = (pageRange.value ?? '').trim();
  text.value = raw;
  textError.value = '';

  if (!raw) {
    selected.value = total.value ? [...allPages.value] : [];
    return;
  }

  const result = parsePageRange(raw, total.value);
  if (result.error) {
    if (total.value) {
      // 页码跟当前文件对不上（多半是换了文件），回到默认全选。
      text.value = '';
      selected.value = [...allPages.value];
    } else {
      selected.value = [];
      textError.value = result.error;
    }
    return;
  }
  selected.value = result.pages;
}

function revalidateText(): void {
  const result = parsePageRange(text.value, total.value);
  if (result.error) {
    textError.value = result.error;
    return;
  }
  textError.value = '';
  selected.value = result.pages;
}

async function initialize(): Promise<void> {
  const seq = ++requestSeq;
  touched = false;
  scrollResetDone = false;
  clearSlowLoadingTimer();
  failedPages.value = [];
  loadedPages.value = [];
  countError.value = '';
  pageCount.value =
    props.file?.pages && props.file.pages > 0 ? props.file.pages : 0;
  applyStoredRange();
  if (pageCount.value > 0) {
    void resetGridScrollOnce();
  }

  const renderId = props.renderId?.trim();
  if (!props.file && !renderId) {
    countLoading.value = false;
    return;
  }

  countLoading.value = true;
  startSlowLoadingTimer();
  try {
    const info = props.file
      ? await api.filePages(props.file.id)
      : await api.contentRenderPages(renderId as string);
    if (seq !== requestSeq) {
      return;
    }
    pageCount.value = info.page_count;
    void resetGridScrollOnce();
  } catch (error) {
    if (seq !== requestSeq) {
      return;
    }
    countError.value =
      error instanceof Error ? error.message : '读取页数失败，请直接输入页码。';
  } finally {
    if (seq === requestSeq) {
      countLoading.value = false;
      clearSlowLoadingTimer();
    }
  }

  if (seq !== requestSeq) {
    return;
  }
  if (touched) {
    revalidateText();
  } else {
    applyStoredRange();
  }
}

function syncTextFromSelection(): void {
  text.value = allSelected.value ? '' : formatPageRange(selected.value);
  textError.value = '';
}

function togglePage(page: number): void {
  touched = true;
  const next = new Set(selected.value);
  if (next.has(page)) {
    next.delete(page);
  } else {
    next.add(page);
  }
  selected.value = [...next].sort((a, b) => a - b);
  syncTextFromSelection();
}

type QuickAction = 'all' | 'none' | 'odd' | 'even' | 'invert';

function quickSelect(action: QuickAction): void {
  const count = pageCount.value;
  if (count <= 0) {
    return;
  }
  touched = true;
  const current = new Set(selected.value);
  let pages: number[];
  switch (action) {
    case 'all':
      pages = [...allPages.value];
      break;
    case 'none':
      pages = [];
      break;
    case 'odd':
      pages = allPages.value.filter((page) => page % 2 === 1);
      break;
    case 'even':
      pages = allPages.value.filter((page) => page % 2 === 0);
      break;
    default:
      pages = allPages.value.filter((page) => !current.has(page));
      break;
  }
  selected.value = pages;
  syncTextFromSelection();
}

function onTextInput(event: Event): void {
  text.value = (event.target as HTMLInputElement).value;
  touched = true;
  revalidateText();
}

const quickActive = computed<string>(() => {
  const count = pageCount.value;
  if (count <= 0) {
    return '';
  }
  if (!selected.value.length) {
    return 'none';
  }
  if (selected.value.length === count) {
    return 'all';
  }
  if (selected.value.every((page) => page % 2 === 1)) {
    return selected.value.length === Math.ceil(count / 2) ? 'odd' : '';
  }
  if (selected.value.every((page) => page % 2 === 0)) {
    return selected.value.length === Math.floor(count / 2) ? 'even' : '';
  }
  return '';
});

const canConfirm = computed(() => {
  if (textError.value) {
    return false;
  }
  if (total.value) {
    return selected.value.length > 0;
  }
  // 读不到页数时，留空表示全部页，输入了内容则按已解析的页码确认。
  return !text.value.trim() || selected.value.length > 0;
});

const confirmLabel = computed(() => {
  const order = reverse.value ? ' · 倒序' : '';
  if (total.value && selected.value.length) {
    return allSelected.value
      ? `确定（全部 ${pageCount.value} 页${order}）`
      : `确定（已选 ${selected.value.length} 页${order}）`;
  }
  return reverse.value ? '确定（倒序）' : '确定';
});

const inputPlaceholder = computed(() =>
  total.value && selected.value.length === 0
    ? '已取消全部页码，请重新选择或输入页码'
    : '留空=全部页，例如 1-3,5',
);

const loadingHint = computed(() => {
  if (props.file?.kind === 'word') {
    return 'Word 文件第一次打开要先转换成 PDF，可能要等几十秒。';
  }
  if (!pageCount.value) {
    return '正在读取页数…';
  }
  return '正在读取页数和页面缩略图…';
});

const sourceName = computed(
  () => props.file?.name || props.title || '当前文档',
);

const subtitle = computed(() => {
  if (!props.file && !props.renderId) {
    return '还没有选择文件，可以先输入页码。';
  }
  if (pageCount.value > 0) {
    return `${sourceName.value} · 共 ${pageCount.value} 页`;
  }
  if (countLoading.value) {
    return `${sourceName.value} · 正在读取页数…`;
  }
  return `${sourceName.value} · 暂时读不到页数`;
});

function pageThumbUrl(page: number): string {
  if (props.file) {
    return api.filePageUrl(props.file.id, page, THUMB_WIDTH);
  }
  const renderId = props.renderId?.trim();
  return renderId ? api.contentRenderPageUrl(renderId, page, THUMB_WIDTH) : '';
}

function markLoaded(page: number): void {
  if (!loadedSet.value.has(page)) {
    loadedPages.value = [...loadedPages.value, page];
  }
}

function markFailed(page: number): void {
  markLoaded(page);
  if (!failedSet.value.has(page)) {
    failedPages.value = [...failedPages.value, page];
  }
}

function confirm(): void {
  if (!canConfirm.value) {
    return;
  }
  if (total.value) {
    pageRange.value = allSelected.value ? null : formatPageRange(selected.value);
  } else {
    const raw = text.value.trim();
    pageRange.value = raw ? formatPageRange(selected.value) : null;
  }
  reverseOrder.value = reverse.value;
  emit('close');
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key !== 'Escape') {
    return;
  }
  event.preventDefault();
  // 页码窗口可能叠在“打印本机文件”窗口上，只关最上面这一层。
  event.stopImmediatePropagation();
  emit('close');
}

watch(
  () => props.open,
  (open) => {
    if (open) {
      reverse.value = Boolean(reverseOrder.value);
      previousOverflow = document.body.style.overflow;
      document.body.style.overflow = 'hidden';
      window.addEventListener('keydown', onKeydown, true);
      listening = true;
      void initialize();
    } else {
      document.body.style.overflow = previousOverflow;
      clearSlowLoadingTimer();
      if (listening) {
        window.removeEventListener('keydown', onKeydown, true);
        listening = false;
      }
    }
  },
);

watch(
  () => [props.file?.id, props.renderId] as const,
  () => {
    if (props.open) {
      void initialize();
    }
  },
);

onBeforeUnmount(() => {
  document.body.style.overflow = previousOverflow;
  clearSlowLoadingTimer();
  if (listening) {
    window.removeEventListener('keydown', onKeydown, true);
    listening = false;
  }
});
</script>

<template>
  <Teleport to="body">
    <Transition name="page-picker">
      <div v-if="open" class="overlay" @click.self="emit('close')">
        <section class="modal" role="dialog" aria-modal="true" aria-label="选择打印页码">
          <header class="modal-head">
            <div class="head-copy">
              <h2>选择打印页码</h2>
              <p :title="file?.name || title">{{ subtitle }}</p>
            </div>
            <button type="button" class="icon-button" aria-label="关闭" @click="emit('close')">
              ×
            </button>
          </header>

          <div class="input-row">
            <label class="page-input">
              <span>直接输入页码</span>
              <input
                type="text"
                inputmode="numeric"
                :value="text"
                :placeholder="inputPlaceholder"
                @input="onTextInput"
              />
            </label>
            <p v-if="textError" class="input-error">{{ textError }}</p>
            <p v-else class="input-hint">支持 1-3,5 这样的写法，留空表示全部页。</p>
          </div>

          <div class="toolbar">
            <div class="quick-group">
              <button
                type="button"
                class="quick-button"
                :class="{ active: quickActive === 'all' }"
                :disabled="!pageCount"
                @click="quickSelect('all')"
              >
                全选
              </button>
              <button
                type="button"
                class="quick-button"
                :class="{ active: quickActive === 'none' }"
                :disabled="!pageCount"
                @click="quickSelect('none')"
              >
                全不选
              </button>
              <button
                type="button"
                class="quick-button"
                :class="{ active: quickActive === 'odd' }"
                :disabled="!pageCount"
                @click="quickSelect('odd')"
              >
                奇数页
              </button>
              <button
                type="button"
                class="quick-button"
                :class="{ active: quickActive === 'even' }"
                :disabled="!pageCount"
                @click="quickSelect('even')"
              >
                偶数页
              </button>
              <button
                type="button"
                class="quick-button"
                :disabled="!pageCount"
                @click="quickSelect('invert')"
              >
                反选
              </button>
            </div>
            <div class="order-group" role="group" aria-label="打印顺序">
              <button
                type="button"
                class="order-button"
                :class="{ active: !reverse }"
                :aria-pressed="!reverse"
                @click="reverse = false"
              >
                正序
              </button>
              <button
                type="button"
                class="order-button"
                :class="{ active: reverse }"
                :aria-pressed="reverse"
                title="从最后一页往前打印"
                @click="reverse = true"
              >
                倒序
              </button>
            </div>
            <span v-if="pageCount" class="selected-count">
              已选 {{ selectionCount }} / {{ pageCount }} 页
            </span>
          </div>

          <div v-if="slowLoading && pageCount" class="loading-banner" role="status">
            <LoadingSpinner :size="15" label="正在准备页面预览" />
            <span>{{ loadingHint }}</span>
          </div>

          <div v-if="pageCount" ref="gridRef" class="grid-scroll">
            <div class="page-grid">
              <button
                v-for="page in pageCount"
                :key="page"
                type="button"
                class="tile"
                :class="{
                  selected: selectedSet.has(page),
                  loaded: loadedSet.has(page),
                }"
                :aria-pressed="selectedSet.has(page)"
                :aria-label="`第 ${page} 页`"
                @click="togglePage(page)"
              >
                <span
                  v-if="!loadedSet.has(page)"
                  class="tile-loading"
                  aria-hidden="true"
                ></span>
                <img
                  v-if="!failedSet.has(page)"
                  :src="pageThumbUrl(page)"
                  :alt="`第 ${page} 页`"
                  loading="lazy"
                  @load="markLoaded(page)"
                  @error="markFailed(page)"
                />
                <span v-else class="tile-fallback">
                  <AppIcon name="file" :size="24" />
                  <span>第 {{ page }} 页</span>
                </span>
                <span class="order">{{ page }}</span>
                <span v-if="selectedSet.has(page)" class="check" aria-hidden="true">✓</span>
              </button>
            </div>
          </div>

          <div v-else class="preview-state">
            <div v-if="countLoading" class="skeleton-grid" aria-hidden="true">
              <span v-for="n in 8" :key="n" class="skeleton-tile"></span>
            </div>
            <div class="state-copy">
              <template v-if="countLoading">
                <LoadingSpinner :size="26" label="正在准备页面预览" />
                <p class="state-title">正在准备页面预览…</p>
                <p class="state-hint">{{ loadingHint }}</p>
              </template>
              <template v-else>
                <AppIcon name="file" :size="34" />
                <p class="state-title">
                  {{ countError || '暂时没有可勾选的页面，请直接输入页码。' }}
                </p>
              </template>
            </div>
          </div>

          <footer class="modal-foot">
            <span v-if="total && selected.length === 0" class="foot-warning">
              请至少选择一页
            </span>
            <button type="button" class="ghost-button" @click="emit('close')">取消</button>
            <button type="button" class="confirm-button" :disabled="!canConfirm" @click="confirm">
              {{ confirmLabel }}
            </button>
          </footer>
        </section>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  z-index: 90;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(16, 42, 72, 0.46);
  backdrop-filter: blur(2px);
}

.modal {
  width: min(920px, 94vw);
  max-height: 90vh;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 20px 22px;
  border-radius: 16px;
  background: #fbfdff;
  box-shadow: 0 24px 70px rgba(12, 45, 90, 0.28);
  overflow: hidden;
}

.modal-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.head-copy {
  min-width: 0;
}

.modal-head h2 {
  margin: 0;
  font-size: 20px;
  color: #143253;
}

.modal-head p {
  margin: 4px 0 0;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12.5px;
  color: #7089a3;
}

.icon-button {
  width: 32px;
  height: 32px;
  flex: none;
  border: none;
  border-radius: 8px;
  background: #eef5ff;
  color: #5f7f9f;
  font-size: 22px;
  line-height: 1;
  cursor: pointer;
}

.icon-button:hover {
  background: #dfeeff;
  color: #2f7cf6;
}

.input-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 14px;
  padding: 10px 12px;
  border: 1px solid #e3eefb;
  border-radius: 10px;
  background: #f7fbff;
}

.page-input {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.page-input span {
  flex: none;
  font-size: 12.5px;
  color: #5f7f9f;
}

.page-input input {
  width: min(320px, 44vw);
  height: 36px;
  border: 1.5px solid #e0ebf7;
  border-radius: 7px;
  padding: 0 10px;
  background: #fff;
  color: #1d3853;
  font-size: 13px;
  outline: none;
}

.page-input input:focus {
  border-color: #9fc8fb;
}

.input-hint,
.input-error {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
}

.input-hint {
  color: #8aa2ba;
}

.input-error {
  color: #d64545;
}

.toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 14px;
  min-height: 30px;
}

.quick-group {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.quick-button {
  height: 30px;
  padding: 0 12px;
  border: 1px solid #dce8f6;
  border-radius: 999px;
  background: #fff;
  color: #4f7093;
  font-size: 12.5px;
  cursor: pointer;
}

.quick-button:hover:not(:disabled) {
  border-color: #a9cdf8;
  color: #2f7cf6;
}

.quick-button.active {
  border-color: #2f7cf6;
  background: #eaf3ff;
  color: #2f7cf6;
  font-weight: 600;
}

.quick-button:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.order-group {
  flex: none;
  display: flex;
  gap: 2px;
  height: 30px;
  padding: 2px;
  border-radius: 999px;
  background: #eef5ff;
}

.order-button {
  border: none;
  border-radius: 999px;
  padding: 0 12px;
  background: transparent;
  color: #5f7f9f;
  font-size: 12.5px;
  cursor: pointer;
}

.order-button:hover:not(.active) {
  color: #2f7cf6;
}

.order-button.active {
  background: #fff;
  color: #2f7cf6;
  font-weight: 600;
  box-shadow: 0 1px 3px rgba(31, 111, 237, 0.16);
}

.selected-count {
  margin-left: auto;
  font-size: 12.5px;
  color: #5f7f9f;
}

.loading-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border: 1px solid #dbeafa;
  border-radius: 9px;
  background: #f4f9ff;
  color: #5f7f9f;
  font-size: 12.5px;
  line-height: 1.5;
}

.grid-scroll {
  flex: 0 1 auto;
  min-height: 0;
  max-height: 46vh;
  overflow-y: auto;
  padding: 4px;
}

.page-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(124px, 1fr));
  align-content: start;
  gap: 10px;
}

.tile {
  position: relative;
  aspect-ratio: 3 / 4;
  border: 2px solid transparent;
  border-radius: 9px;
  padding: 0;
  overflow: hidden;
  background: #eef5ff;
  cursor: pointer;
}

.tile:hover {
  border-color: #b9d6fb;
}

.tile.selected {
  border-color: #2f7cf6;
  box-shadow: 0 0 0 2px rgba(47, 124, 246, 0.16);
}

.tile-loading {
  position: absolute;
  inset: 0;
  background: linear-gradient(
    100deg,
    #eef5ff 20%,
    #f9fcff 42%,
    #eef5ff 64%
  );
  background-size: 220% 100%;
  animation: page-shimmer 1.4s ease-in-out infinite;
}

@keyframes page-shimmer {
  0% {
    background-position: 120% 0;
  }
  100% {
    background-position: -120% 0;
  }
}

.tile img {
  position: relative;
  z-index: 1;
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
  background: #fff;
  opacity: 0;
  transition: opacity 0.2s ease;
}

.tile.loaded img {
  opacity: 1;
}

.tile-fallback {
  position: absolute;
  z-index: 1;
  inset: 0;
  display: grid;
  place-items: center;
  align-content: center;
  gap: 6px;
  background: #eef5ff;
  color: #8aa3bd;
  font-size: 12px;
}

.order {
  position: absolute;
  z-index: 2;
  left: 6px;
  bottom: 6px;
  min-width: 22px;
  padding: 1px 7px;
  border-radius: 999px;
  background: rgba(16, 42, 72, 0.6);
  color: #fff;
  font-size: 11px;
  line-height: 1.6;
}

.check {
  position: absolute;
  z-index: 2;
  top: 6px;
  right: 6px;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: #2f7cf6;
  color: #fff;
  font-size: 13px;
  font-weight: 700;
}

.preview-state {
  flex: 0 1 auto;
  min-height: 150px;
  max-height: 46vh;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 16px;
  padding: 18px;
  border: 1.5px dashed #dbe9f8;
  border-radius: 10px;
  color: #8aa3bd;
  text-align: center;
  overflow-y: auto;
}

.skeleton-grid {
  display: grid;
  grid-template-columns: repeat(4, 58px);
  gap: 8px;
}

.skeleton-tile {
  aspect-ratio: 3 / 4;
  border: 1px solid #e6effb;
  border-radius: 7px;
  background: linear-gradient(
    100deg,
    #eef5ff 20%,
    #f9fcff 42%,
    #eef5ff 64%
  );
  background-size: 220% 100%;
  animation: page-shimmer 1.4s ease-in-out infinite;
}

.state-copy {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 5px;
  max-width: 520px;
}

.state-title {
  margin: 0;
  color: #5f7f9f;
  font-size: 13px;
  line-height: 1.6;
}

.state-hint {
  margin: 0;
  color: #8aa2ba;
  font-size: 12px;
  line-height: 1.6;
}

.modal-foot {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 12px;
  padding-top: 2px;
}

.foot-warning {
  margin-right: auto;
  font-size: 12.5px;
  color: #d64545;
}

.ghost-button {
  height: 40px;
  padding: 0 18px;
  border: 1px solid #dce8f6;
  border-radius: 9px;
  background: #fff;
  color: #5f7f9f;
  font-size: 13px;
  cursor: pointer;
}

.confirm-button {
  height: 40px;
  padding: 0 22px;
  border: none;
  border-radius: 9px;
  background: #2f7cf6;
  color: #fff;
  font-size: 14px;
  font-weight: 700;
  cursor: pointer;
}

.confirm-button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.page-picker-enter-active,
.page-picker-leave-active {
  transition: opacity 0.18s ease;
}

.page-picker-enter-active .modal,
.page-picker-leave-active .modal {
  transition: transform 0.18s ease;
}

.page-picker-enter-from,
.page-picker-leave-to {
  opacity: 0;
}

.page-picker-enter-from .modal,
.page-picker-leave-to .modal {
  transform: translateY(10px) scale(0.98);
}
</style>
