<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import LoadingSpinner from './LoadingSpinner.vue';

const props = defineProps<{
  open: boolean;
  title?: string;
  images: { src: string; label: string }[];
  initial?: number;
}>();

const emit = defineEmits<{ close: [] }>();

const MIN_SCALE = 0.5;
const MAX_SCALE = 8;

const index = ref(0);
const scale = ref(1);
const offsetX = ref(0);
const offsetY = ref(0);
const dragging = ref(false);
const loading = ref(false);
const failed = ref(false);
const stageRef = ref<HTMLElement | null>(null);

let dragPointerId: number | null = null;
let dragStartX = 0;
let dragStartY = 0;
let dragOriginX = 0;
let dragOriginY = 0;

const total = computed(() => props.images.length);
const current = computed(() => props.images[index.value] ?? null);
const canSwitch = computed(() => total.value > 1);
const canZoom = computed(() => Boolean(current.value) && !failed.value);
const canZoomIn = computed(() => scale.value < MAX_SCALE - 1e-3);
const canZoomOut = computed(() => scale.value > MIN_SCALE + 1e-3);
const zoomPercent = computed(() => Math.round(scale.value * 100));
const imageStyle = computed(() => ({
  transform: `translate(${offsetX.value}px, ${offsetY.value}px) scale(${scale.value})`,
}));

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

function clampIndex(value: number): number {
  if (!total.value) {
    return 0;
  }
  return Math.min(total.value - 1, Math.max(0, value));
}

function onWheel(event: WheelEvent): void {
  if (!canZoom.value) {
    return;
  }
  const target = stageRef.value;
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

function stepPage(delta: number): void {
  if (!canSwitch.value) {
    return;
  }
  const next = clampIndex(index.value + delta);
  if (next !== index.value) {
    index.value = next;
  }
}

function onImageLoad(): void {
  loading.value = false;
  failed.value = false;
}

function onImageError(): void {
  loading.value = false;
  failed.value = true;
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    event.preventDefault();
    // 缩放窗口叠在图片检查单上，只关最上面这一层。
    event.stopImmediatePropagation();
    emit('close');
    return;
  }
  if (event.key === 'ArrowLeft') {
    event.preventDefault();
    stepPage(-1);
  } else if (event.key === 'ArrowRight') {
    event.preventDefault();
    stepPage(1);
  } else if (event.key === '+' || event.key === '=') {
    event.preventDefault();
    zoomBy(1.25);
  } else if (event.key === '-') {
    event.preventDefault();
    zoomBy(1 / 1.25);
  } else if (event.key === '0') {
    event.preventDefault();
    resetView();
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) {
      index.value = clampIndex(props.initial ?? 0);
      resetView();
      failed.value = false;
      loading.value = Boolean(current.value?.src);
      window.addEventListener('keydown', onKeydown, true);
    } else {
      window.removeEventListener('keydown', onKeydown, true);
      dragging.value = false;
      dragPointerId = null;
    }
  },
);

watch(
  () => props.initial,
  (value) => {
    if (props.open) {
      index.value = clampIndex(value ?? 0);
    }
  },
);

watch(
  () => current.value?.src,
  (src) => {
    resetView();
    failed.value = false;
    loading.value = Boolean(src);
  },
);

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onKeydown, true);
});
</script>

<template>
  <Teleport to="body">
    <Transition name="image-zoom">
      <div v-if="open" class="overlay" @click.self="emit('close')">
        <section
          class="viewer"
          role="dialog"
          aria-modal="true"
          :aria-label="title || '查看图片'"
        >
          <header class="viewer-head">
            <div class="head-copy">
              <strong>{{ title || '图片预览' }}</strong>
              <span v-if="canSwitch && current" class="page-label">
                {{ current.label }} · {{ index + 1 }} / {{ total }}
              </span>
            </div>
            <button
              type="button"
              class="close-button"
              aria-label="关闭"
              @click="emit('close')"
            >
              ×
            </button>
          </header>

          <div
            ref="stageRef"
            class="stage"
            :class="{ dragging, zoomable: canZoom }"
            :title="canZoom ? '滚轮缩放，拖动平移，双击重置' : undefined"
            @wheel="onWheel"
            @pointerdown="onPointerDown"
            @pointermove="onPointerMove"
            @pointerup="onPointerUp"
            @pointercancel="onPointerUp"
            @dblclick="resetView"
          >
            <img
              v-if="current && !failed"
              :src="current.src"
              :alt="current.label"
              :style="imageStyle"
              draggable="false"
              @load="onImageLoad"
              @error="onImageError"
            />
            <div v-if="loading && !failed" class="state">
              <LoadingSpinner :size="28" label="正在加载图片" />
            </div>
            <div v-else-if="failed" class="state">
              <p>图片暂时打不开，请稍后再试。</p>
            </div>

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
            </div>

            <div v-if="canSwitch" class="page-nav" @pointerdown.stop @dblclick.stop>
              <button
                type="button"
                aria-label="上一页"
                :disabled="index <= 0"
                @click="stepPage(-1)"
              >
                ‹
              </button>
              <span>{{ index + 1 }} / {{ total }}</span>
              <button
                type="button"
                aria-label="下一页"
                :disabled="index >= total - 1"
                @click="stepPage(1)"
              >
                ›
              </button>
            </div>
          </div>

          <footer class="viewer-foot">
            <span v-if="current">{{ current.label }}</span>
            <span>滚轮缩放 · 拖动平移 · 双击重置</span>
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
  z-index: 110;
  display: grid;
  place-items: center;
  padding: 18px;
  background: rgba(8, 20, 36, 0.88);
  backdrop-filter: blur(3px);
}

.viewer {
  width: min(1200px, 96vw);
  height: calc(100vh - 36px);
  max-height: 94vh;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.viewer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 0 6px;
  color: #eaf3ff;
}

.head-copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.head-copy strong {
  font-size: 15px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.page-label {
  font-size: 12px;
  color: #9fb8d4;
}

.close-button {
  flex: none;
  width: 34px;
  height: 34px;
  border: none;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.12);
  color: #eaf3ff;
  font-size: 22px;
  line-height: 1;
  cursor: pointer;
}

.close-button:hover {
  background: rgba(255, 255, 255, 0.22);
}

.stage {
  position: relative;
  flex: 1;
  min-height: 0;
  border-radius: 12px;
  background: rgba(16, 32, 52, 0.65);
  overflow: hidden;
  touch-action: none;
  user-select: none;
  display: grid;
  place-items: center;
}

.stage.zoomable {
  cursor: grab;
}

.stage.dragging {
  cursor: grabbing;
}

.stage img {
  position: absolute;
  inset: 16px;
  width: calc(100% - 32px);
  height: calc(100% - 32px);
  object-fit: contain;
  transform-origin: center;
  will-change: transform;
  -webkit-user-drag: none;
  user-select: none;
}

.state {
  display: grid;
  place-items: center;
  gap: 8px;
  color: #bdd2e8;
  font-size: 13px;
}

.state p {
  margin: 0;
}

.zoom-tools {
  position: absolute;
  right: 14px;
  bottom: 14px;
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 4px;
  border-radius: 9px;
  background: rgba(9, 24, 42, 0.82);
  border: 1px solid rgba(160, 200, 240, 0.22);
}

.zoom-tools button {
  min-width: 30px;
  height: 28px;
  padding: 0 7px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: #dcecff;
  font-size: 15px;
  cursor: pointer;
}

.zoom-tools button:hover:not(:disabled) {
  background: rgba(255, 255, 255, 0.12);
}

.zoom-tools button:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

.zoom-reset {
  min-width: 56px !important;
  font-size: 12px !important;
}

.page-nav {
  position: absolute;
  left: 50%;
  bottom: 14px;
  transform: translateX(-50%);
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 4px 10px;
  border-radius: 999px;
  background: rgba(9, 24, 42, 0.82);
  border: 1px solid rgba(160, 200, 240, 0.22);
  color: #dcecff;
  font-size: 12px;
}

.page-nav button {
  width: 28px;
  height: 26px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: #dcecff;
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}

.page-nav button:hover:not(:disabled) {
  background: rgba(255, 255, 255, 0.12);
}

.page-nav button:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

.viewer-foot {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  padding: 0 6px;
  color: #8fa8c4;
  font-size: 12px;
}

.image-zoom-enter-active,
.image-zoom-leave-active {
  transition: opacity 0.16s ease;
}

.image-zoom-enter-from,
.image-zoom-leave-to {
  opacity: 0;
}

@media (max-width: 640px) {
  .viewer {
    height: calc(100vh - 24px);
  }

  .viewer-foot {
    display: none;
  }
}
</style>
