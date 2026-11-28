<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import type { FileItem, ImageReport } from '../types';
import { api } from '../api/client';
import AppIcon from './AppIcon.vue';
import ImageZoomModal from './ImageZoomModal.vue';
import LoadingSpinner from './LoadingSpinner.vue';

const props = withDefaults(
  defineProps<{ file?: FileItem; allowAdjust?: boolean }>(),
  { allowAdjust: true },
);
const emit = defineEmits<{ adjust: []; changed: [] }>();

const page = ref(1);
const pageCount = ref(0);
const loading = ref(false);
const error = ref('');
const report = ref<ImageReport | null>(null);
const variant = ref<'processed' | 'original'>('processed');
let requestSeq = 0;

const isImage = computed(() => props.file?.kind === 'image');

const aiStatus = computed(
  () => report.value?.ai_status ?? props.file?.image?.ai_status ?? '',
);
const aiWorking = computed(() => {
  const mode = report.value?.mode ?? props.file?.image?.mode;
  return (
    isImage.value &&
    mode !== 'original' &&
    (aiStatus.value === 'queued' ||
      aiStatus.value === 'reviewing' ||
      aiStatus.value === 'optimizing')
  );
});
// 文件列表的进度随 WebSocket 刷新，比 report 更实时；report 作为兜底。
const aiActivity = computed(
  () =>
    props.file?.image?.activity?.trim() ||
    report.value?.activity?.trim() ||
    '',
);
const aiWorkingText = computed(() => {
  if (aiActivity.value) {
    return `AI ${aiActivity.value}`;
  }
  return aiStatus.value === 'optimizing'
    ? 'AI 正在整理这张图片'
    : 'AI 正在识别这张图片';
});

const canAdjust = computed(() => props.allowAdjust);
const showToggle = computed(
  () =>
    isImage.value &&
    report.value?.analyzed &&
    report.value.mode === 'auto' &&
    report.value.verdict === 'printable',
);
const effectivePageCount = computed(() => {
  if (!isImage.value) {
    return pageCount.value;
  }
  if (variant.value === 'original') {
    return 1;
  }
  return report.value?.analyzed ? report.value.page_count : pageCount.value || 1;
});

watch(
  () => props.file?.id,
  () => {
    void loadPages();
  },
  { immediate: true },
);

watch(
  () => props.file?.image?.revision,
  (next, previous) => {
    if (next && next !== previous) {
      // AI 处理中 revision 会频繁变化。静默刷新，保留当前预览，
      // 等新图预加载完成后再替换，避免整块预览闪一下。
      void loadPages(true);
    }
  },
);

function preloadImage(src: string): Promise<void> {
  return new Promise((resolve) => {
    if (!src) {
      resolve();
      return;
    }
    const image = new Image();
    // 预览接口都在本机；加超时兜底，避免单张图卡住界面刷新。
    const finish = () => {
      window.clearTimeout(timer);
      resolve();
    };
    const timer = window.setTimeout(finish, 2000);
    image.onload = finish;
    image.onerror = finish;
    image.src = src;
  });
}

async function loadPages(soft = false): Promise<void> {
  const file = props.file;
  if (!file) {
    page.value = 1;
    pageCount.value = 0;
    error.value = '';
    report.value = null;
    variant.value = 'processed';
    loading.value = false;
    return;
  }
  const seq = ++requestSeq;
  if (!soft) {
    page.value = 1;
    pageCount.value = 0;
    error.value = '';
    report.value = null;
    variant.value = 'processed';
    loading.value = true;
  } else {
    // 软刷新不清空旧 report/页数/缩放，界面保持可读。
    error.value = '';
  }
  try {
    if (file.kind === 'image') {
      let imageReport: ImageReport | null = null;
      try {
        imageReport = await api.imageReport(file.id);
      } catch {
        imageReport = null;
      }
      if (seq !== requestSeq) {
        return;
      }
      if (imageReport?.analyzed) {
        const count = Math.max(1, imageReport.page_count);
        const nextPage = Math.min(Math.max(1, page.value), count);
        const targetVariant = soft
          ? variant.value
          : imageReport.mode === 'original'
            ? 'original'
            : 'processed';
        // 先预加载新版本，再切换 src，避免浏览器短暂显示空白。
        await preloadImage(
          api.filePageUrl(
            file.id,
            nextPage,
            undefined,
            targetVariant,
            imageReport.revision,
          ),
        );
        if (seq !== requestSeq) {
          return;
        }
        page.value = nextPage;
        pageCount.value = count;
        variant.value = targetVariant;
        report.value = imageReport;
      } else {
        const info = await api.filePages(file.id).catch(() => null);
        if (seq !== requestSeq) {
          return;
        }
        const count = info?.page_count || file.pages || 1;
        const nextPage = Math.min(Math.max(1, page.value), Math.max(1, count));
        if (imageReport) {
          await preloadImage(
            api.filePageUrl(
              file.id,
              nextPage,
              undefined,
              variant.value,
              imageReport.revision,
            ),
          );
          if (seq !== requestSeq) {
            return;
          }
        }
        pageCount.value = count;
        page.value = nextPage;
        // 软刷新拿不到 report 时保留旧内容，避免预览被清空。
        if (imageReport || !soft) {
          report.value = imageReport;
        }
      }
    } else {
      const info = await api.filePages(file.id);
      if (seq !== requestSeq) {
        return;
      }
      pageCount.value = info.page_count;
    }
  } catch (value) {
    // 软刷新失败时保留旧预览，不把整块区域切到错误态。
    if (seq === requestSeq && !soft) {
      error.value = value instanceof Error ? value.message : String(value);
    }
  } finally {
    if (seq === requestSeq) {
      loading.value = false;
    }
  }
}

const pageSrc = computed(() => {
  if (!props.file) {
    return '';
  }
  if (isImage.value) {
    return api.filePageUrl(
      props.file.id,
      page.value,
      undefined,
      variant.value,
      report.value?.revision,
    );
  }
  return api.filePageUrl(props.file.id, page.value);
});

// 切换文件、页码或原图/AI 版本后，缩放状态回到默认。
// revision 变化（AI 正在处理）不重置缩放，否则预览会反复跳回 100%。
watch([() => props.file?.id, page, variant], () => {
  resetView();
});

const canPrev = computed(() => page.value > 1);
const canNext = computed(() => page.value < effectivePageCount.value);

// 预览画布：滚轮以光标为中心缩放，按住拖动平移，双击重置。
const MIN_SCALE = 0.5;
const MAX_SCALE = 8;

const scale = ref(1);
const offsetX = ref(0);
const offsetY = ref(0);
const dragging = ref(false);
let dragPointerId: number | null = null;
let dragStartX = 0;
let dragStartY = 0;
let dragOriginX = 0;
let dragOriginY = 0;

const canZoom = computed(
  () => Boolean(props.file) && !loading.value && !error.value && effectivePageCount.value > 0,
);
const canZoomIn = computed(() => scale.value < MAX_SCALE - 1e-3);
const canZoomOut = computed(() => scale.value > MIN_SCALE + 1e-3);
const zoomPercent = computed(() => Math.round(scale.value * 100));
const imageStyle = computed(() => ({
  transform: `translate(${offsetX.value}px, ${offsetY.value}px) scale(${scale.value})`,
}));

// 全屏灯箱：展示当前文件的所有预览页，打开时定位到当前页。
const fullscreenOpen = ref(false);

const fullscreenImages = computed(() => {
  const file = props.file;
  if (!file || loading.value || error.value || effectivePageCount.value <= 0) {
    return [];
  }
  const count = effectivePageCount.value;
  return Array.from({ length: count }, (_, index) => {
    const pageNumber = index + 1;
    return {
      src: isImage.value
        ? api.filePageUrl(
            file.id,
            pageNumber,
            undefined,
            variant.value,
            report.value?.revision,
          )
        : api.filePageUrl(file.id, pageNumber),
      label: count > 1 ? `第 ${pageNumber} 页` : file.name,
    };
  });
});

const fullscreenInitial = computed(() => Math.max(0, page.value - 1));

function clampScale(value: number): number {
  return Math.min(MAX_SCALE, Math.max(MIN_SCALE, value));
}

function zoomAt(nextScale: number, anchorX: number, anchorY: number): void {
  const next = clampScale(nextScale);
  if (Math.abs(next - scale.value) < 1e-4) {
    return;
  }
  const ratio = next / scale.value;
  offsetX.value = anchorX - ratio * (anchorX - offsetX.value);
  offsetY.value = anchorY - ratio * (anchorY - offsetY.value);
  scale.value = next;
}

function zoomBy(factor: number): void {
  zoomAt(scale.value * factor, 0, 0);
}

function resetView(): void {
  scale.value = 1;
  offsetX.value = 0;
  offsetY.value = 0;
}

function onWheel(event: WheelEvent): void {
  if (!canZoom.value) {
    return;
  }
  const target = event.currentTarget as HTMLElement | null;
  if (!target) {
    return;
  }
  event.preventDefault();
  const rect = target.getBoundingClientRect();
  const anchorX = event.clientX - (rect.left + rect.width / 2);
  const anchorY = event.clientY - (rect.top + rect.height / 2);
  zoomAt(scale.value * Math.exp(-event.deltaY * 0.0015), anchorX, anchorY);
}

function onPointerDown(event: PointerEvent): void {
  if (!canZoom.value || event.button !== 0) {
    return;
  }
  const target = event.currentTarget as HTMLElement | null;
  if (!target) {
    return;
  }
  dragPointerId = event.pointerId;
  dragging.value = true;
  dragStartX = event.clientX;
  dragStartY = event.clientY;
  dragOriginX = offsetX.value;
  dragOriginY = offsetY.value;
  target.setPointerCapture(event.pointerId);
}

function onPointerMove(event: PointerEvent): void {
  if (!dragging.value || event.pointerId !== dragPointerId) {
    return;
  }
  offsetX.value = dragOriginX + (event.clientX - dragStartX);
  offsetY.value = dragOriginY + (event.clientY - dragStartY);
}

function onPointerUp(event: PointerEvent): void {
  if (event.pointerId !== dragPointerId) {
    return;
  }
  const target = event.currentTarget as HTMLElement | null;
  if (target?.hasPointerCapture(event.pointerId)) {
    target.releasePointerCapture(event.pointerId);
  }
  dragPointerId = null;
  dragging.value = false;
}

const actionsText = computed(() => {
  const current = report.value;
  if (!current) {
    return '按原图打印';
  }
  if (current.mode === 'original') {
    return '按原图打印';
  }
  if (current.ai_pending) {
    return (
      current.activity?.trim() ||
      props.file?.image?.activity?.trim() ||
      'AI 正在识别图片'
    );
  }
  if (current.verdict === 'clean') {
    return '白底黑字数字图，无需优化';
  }
  if (current.verdict === 'other') {
    return '非学习内容';
  }
  if (current.verdict === 'unreadable') {
    return '图片太模糊或太暗，建议重拍';
  }
  if (current.summary) {
    return current.summary;
  }
  const actions = current.actions.filter(Boolean);
  return actions.length ? actions.join(' · ') : '按原图打印';
});

const warningText = computed(() => {
  if (!report.value || report.value.mode !== 'auto') {
    return '';
  }
  return report.value.issues
    .filter((issue) => issue.severity === 'confirm')
    .map((issue) => issue.message)
    .join('；');
});

function setVariant(next: 'processed' | 'original'): void {
  if (variant.value === next) {
    return;
  }
  error.value = '';
  variant.value = next;
  page.value = 1;
}

function prevPage(): void {
  if (canPrev.value) {
    error.value = '';
    page.value -= 1;
  }
}

function nextPage(): void {
  if (canNext.value) {
    error.value = '';
    page.value += 1;
  }
}

function onImageError(): void {
  if (variant.value === 'processed') {
    // 处理失败时退回原图，让家人至少能看到文件。
    variant.value = 'original';
    page.value = 1;
    error.value = '';
    return;
  }
  error.value = '这一页预览打不开，请重试。';
}

async function useOriginal(): Promise<void> {
  const file = props.file;
  if (!file) {
    return;
  }
  try {
    report.value = await api.patchImageAdjustment(file.id, { mode: 'original' });
    variant.value = 'original';
    page.value = 1;
    pageCount.value = 1;
    emit('changed');
  } catch (value) {
    error.value = value instanceof Error ? value.message : String(value);
  }
}

async function restoreAuto(): Promise<void> {
  const file = props.file;
  if (!file) {
    return;
  }
  try {
    report.value = await api.patchImageAdjustment(file.id, { mode: 'auto' });
    variant.value = 'processed';
    page.value = 1;
    pageCount.value = report.value.page_count;
    emit('changed');
  } catch (value) {
    error.value = value instanceof Error ? value.message : String(value);
  }
}

const summary = computed(() => {
  if (!props.file) {
    return '';
  }
  const pages = effectivePageCount.value || props.file.pages;
  const prefix = pages ? `${pages} 页 · ` : '';
  return `${prefix}${props.file.size_mb} MB`;
});
</script>

<template>
  <section class="preview-card">
    <header class="card-head">
      <h2>文件预览</h2>
      <div class="head-right">
        <span v-if="effectivePageCount > 1" class="page-pill">{{ page }} / {{ effectivePageCount }}</span>
        <div v-if="props.file && showToggle" class="variant-toggle" role="group" aria-label="预览方式">
          <button
            type="button"
            :class="{ active: variant === 'processed' }"
            @click="setVariant('processed')"
          >
            AI 整理后
          </button>
          <button
            type="button"
            :class="{ active: variant === 'original' }"
            @click="setVariant('original')"
          >
            原图
          </button>
        </div>
      </div>
    </header>

    <div v-if="props.file" class="preview-body">
      <div
        class="canvas"
        :class="{ zoomable: canZoom, dragging }"
        :title="canZoom ? '滚轮缩放，拖动平移，双击重置' : undefined"
        @wheel="onWheel"
        @pointerdown="onPointerDown"
        @pointermove="onPointerMove"
        @pointerup="onPointerUp"
        @pointercancel="onPointerUp"
        @dblclick="resetView"
      >
        <img
          v-if="!loading && !error && effectivePageCount > 0"
          :src="pageSrc"
          :alt="`${props.file.name} 第 ${page} 页`"
          :style="imageStyle"
          draggable="false"
          @error="onImageError"
        />
        <Transition name="status-fade">
          <div
            v-if="aiWorking && !error && effectivePageCount > 0"
            class="ai-preview-overlay"
            aria-live="polite"
          >
            <div class="ai-preview-center">
              <strong>{{ aiWorkingText }}</strong>
            </div>
          </div>
        </Transition>
        <div v-if="canZoom" class="zoom-tools" @pointerdown.stop @dblclick.stop>
          <button
            type="button"
            aria-label="缩小"
            title="缩小"
            :disabled="!canZoomOut"
            @click="zoomBy(1 / 1.25)"
          >
            −
          </button>
          <button type="button" class="zoom-reset" title="重置缩放" @click="resetView">
            {{ zoomPercent }}%
          </button>
          <button
            type="button"
            aria-label="放大"
            title="放大"
            :disabled="!canZoomIn"
            @click="zoomBy(1.25)"
          >
            +
          </button>
          <span class="zoom-divider" aria-hidden="true"></span>
          <button
            type="button"
            class="fullscreen-button"
            aria-label="全屏查看"
            title="全屏查看"
            @click="fullscreenOpen = true"
          >
            <AppIcon name="expand" :size="15" />
          </button>
        </div>
        <div
          v-if="(loading && !aiWorking) || Boolean(error) || effectivePageCount <= 0"
          class="placeholder"
        >
          <LoadingSpinner v-if="loading" :size="30" label="正在加载预览" />
          <AppIcon v-else name="file" :size="46" />
          <p v-if="loading">
            {{ props.file.kind === 'word' ? '正在转换 Word 预览…' : '正在加载预览…' }}
          </p>
          <p v-else-if="error">{{ error }}</p>
          <p v-else>预览暂时打不开</p>
        </div>
      </div>

      <div v-if="isImage && report" class="adjust-line">
        <span class="sparkle" aria-hidden="true">✨</span>
        <span class="adjust-text" :title="actionsText">{{ actionsText }}</span>
        <div class="adjust-actions">
          <button
            v-if="warningText && canAdjust"
            type="button"
            class="issue-badge"
            :title="warningText"
            :aria-label="warningText"
            @click="emit('adjust')"
          >
            !
          </button>
          <span
            v-else-if="warningText"
            class="issue-badge static"
            :title="warningText"
            :aria-label="warningText"
          >
            !
          </span>
          <button
            v-if="report.mode === 'auto'"
            type="button"
            class="text-button"
            @click="useOriginal"
          >
            用原图
          </button>
          <button v-else type="button" class="text-button" @click="restoreAuto">
            恢复 AI 结果
          </button>
          <button
            v-if="canAdjust"
            type="button"
            class="text-button strong"
            @click="emit('adjust')"
          >
            调整 ›
          </button>
        </div>
      </div>

      <div v-if="effectivePageCount > 1" class="page-nav">
        <button type="button" :disabled="!canPrev" @click="prevPage">‹ 上一页</button>
        <span>{{ page }} / {{ effectivePageCount }}</span>
        <button type="button" :disabled="!canNext" @click="nextPage">下一页 ›</button>
      </div>

      <div class="preview-meta">
        <strong :title="props.file.name">{{ props.file.name }}</strong>
        <span>{{ summary }}</span>
      </div>
    </div>

    <div v-else class="empty">
      <AppIcon name="file" :size="44" />
      <p>选择一个文件看看</p>
    </div>
  </section>

  <ImageZoomModal
    :open="fullscreenOpen"
    :title="props.file?.name ?? ''"
    :images="fullscreenImages"
    :initial="fullscreenInitial"
    @close="fullscreenOpen = false"
  />
</template>

<style scoped>
.preview-card {
  background: #fff;
  border: 1px solid rgba(90, 150, 225, 0.12);
  border-radius: 12px;
  padding: 16px;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 10px;
}

.card-head h2 {
  margin: 0;
  font-size: 18px;
  color: #17324d;
}

.head-right {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.page-pill {
  padding: 3px 9px;
  border-radius: 6px;
  background: #eef5ff;
  color: #2f7cf6;
  font-size: 11px;
  font-weight: 600;
}

.preview-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.variant-toggle {
  display: inline-flex;
  padding: 2px;
  border-radius: 7px;
  background: #eef5ff;
}

.variant-toggle button {
  border: none;
  border-radius: 5px;
  padding: 4px 10px;
  background: transparent;
  color: #5f7f9f;
  font-size: 11.5px;
  cursor: pointer;
}

.variant-toggle button.active {
  background: #fff;
  color: #2f7cf6;
  font-weight: 600;
  box-shadow: 0 1px 3px rgba(47, 124, 246, 0.16);
}

.canvas {
  position: relative;
  flex: 1;
  min-height: 150px;
  border-radius: 8px;
  background: #f1f6fd;
  display: grid;
  place-items: center;
  overflow: hidden;
  touch-action: none;
  user-select: none;
}

.canvas.zoomable {
  cursor: grab;
}

.canvas.dragging {
  cursor: grabbing;
}

.canvas img {
  position: absolute;
  inset: 10px;
  width: calc(100% - 20px);
  height: calc(100% - 20px);
  object-fit: contain;
  border-radius: 0;
  background: transparent;
  transform-origin: center;
  will-change: transform;
  -webkit-user-drag: none;
  user-select: none;
  transition: opacity 0.25s ease;
}

.ai-preview-overlay {
  position: absolute;
  left: 10px;
  right: 10px;
  top: 10px;
  z-index: 1;
  display: flex;
  justify-content: center;
  pointer-events: none;
}

.ai-preview-center {
  display: flex;
  align-items: center;
  gap: 8px;
  max-width: calc(100% - 24px);
  padding: 7px 14px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.92);
  box-shadow: 0 4px 16px rgba(36, 84, 140, 0.14);
  text-align: center;
}

.ai-preview-center strong {
  max-width: min(320px, 62vw);
  font-size: 12.5px;
  font-weight: 600;
  line-height: 1.4;
  color: #2f6fd0;
}

.status-fade-enter-active,
.status-fade-leave-active {
  transition: opacity 0.2s ease, transform 0.2s ease;
}

.status-fade-enter-from,
.status-fade-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

@media (prefers-reduced-motion: reduce) {
  .ai-preview-shimmer {
    animation: none;
    opacity: 0.35;
  }
}

.zoom-tools {
  position: absolute;
  right: 8px;
  bottom: 8px;
  z-index: 2;
  display: flex;
  align-items: center;
  gap: 2px;
  padding: 3px;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.92);
  box-shadow: 0 2px 10px rgba(24, 65, 115, 0.14);
  backdrop-filter: blur(4px);
}

.zoom-tools button {
  min-width: 26px;
  height: 26px;
  padding: 0 6px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: #3f6f9f;
  font-size: 15px;
  font-weight: 600;
  line-height: 1;
  cursor: pointer;
}

.zoom-tools button:hover:not(:disabled) {
  background: #eef5ff;
  color: #2f7cf6;
}

.zoom-tools button:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

.zoom-tools .zoom-reset {
  min-width: 48px;
  font-size: 11px;
  color: #5f7f9f;
}

.zoom-divider {
  width: 1px;
  height: 16px;
  margin: 0 2px;
  background: #e3eef9;
}

.zoom-tools .fullscreen-button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 5px;
}

.placeholder {
  color: #8aa3bd;
  text-align: center;
  padding: 12px;
}

.placeholder p {
  margin: 8px 0 0;
  font-size: 12.5px;
  line-height: 1.6;
}

.adjust-line {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  font-size: 11.5px;
  color: #5f7f9f;
}

.sparkle {
  flex: none;
  font-size: 12px;
}

.adjust-text {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.adjust-actions {
  flex: none;
  display: flex;
  align-items: center;
  gap: 8px;
}

.text-button {
  border: none;
  background: transparent;
  padding: 0;
  color: #6f89a3;
  font-size: 11.5px;
  cursor: pointer;
}

.text-button:hover {
  color: #2f7cf6;
}

.text-button.strong {
  color: #2f7cf6;
  font-weight: 600;
}

.issue-badge {
  flex: none;
  width: 17px;
  height: 17px;
  padding: 0;
  border: none;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: #e8a33a;
  color: #fff;
  font-size: 10px;
  font-weight: 700;
  line-height: 1;
  cursor: pointer;
}

.issue-badge.static {
  cursor: help;
}

.page-nav {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  font-size: 12px;
  color: #6f89a3;
}

.page-nav button {
  border: 1px solid #dfeafa;
  background: #fff;
  color: #3f6f9f;
  border-radius: 6px;
  padding: 5px 10px;
  font-size: 12px;
  cursor: pointer;
}

.page-nav button:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

.preview-meta {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 3px;
  min-width: 0;
  text-align: center;
}

.preview-meta strong {
  max-width: 100%;
  font-size: 13.5px;
  color: #1c3855;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.preview-meta span {
  font-size: 11.5px;
  color: #8299b1;
}

.empty {
  flex: 1;
  min-height: 140px;
  display: grid;
  place-items: center;
  align-content: center;
  gap: 10px;
  color: #96acc3;
  border: 1.5px dashed #dbe9f8;
  border-radius: 8px;
}

.empty p {
  margin: 0;
  font-size: 13px;
}
</style>
