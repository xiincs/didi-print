<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import type { FileItem, ImageReport } from '../types';
import { api } from '../api/client';
import LoadingSpinner from './LoadingSpinner.vue';

type Point = [number, number];

const props = defineProps<{
  open: boolean;
  file: FileItem | null;
  report: ImageReport | null;
}>();

const emit = defineEmits<{ close: []; saved: [] }>();

const corners = ref<Point[]>([
  [0.03, 0.03],
  [0.97, 0.03],
  [0.97, 0.97],
  [0.03, 0.97],
]);
const editorRef = ref<HTMLElement | null>(null);
const canvasRef = ref<HTMLCanvasElement | null>(null);
const imageReady = ref(false);
const imageError = ref('');
const dragging = ref<number | null>(null);
const saving = ref(false);
const error = ref('');

const rotation = computed(() => {
  const value = Number(props.report?.rotation ?? 0);
  return value === 90 || value === 180 || value === 270 ? value : 0;
});

let moveHandler: ((event: PointerEvent) => void) | null = null;
let upHandler: (() => void) | null = null;

const imageUrl = computed(() =>
  props.file ? api.filePageUrl(props.file.id, 1, 1600, 'original') : '',
);

const polygonPoints = computed(() =>
  corners.value.map((point) => `${point[0] * 100},${point[1] * 100}`).join(' '),
);

const hasManualCorners = computed(() => Boolean(props.report?.corners?.length));

function clamp(value: number): number {
  return Math.min(0.995, Math.max(0.005, value));
}

function fullCorners(): Point[] {
  return [
    [0.03, 0.03],
    [0.97, 0.03],
    [0.97, 0.97],
    [0.03, 0.97],
  ];
}

/** 原图坐标 → 当前旋转方向下的显示坐标。 */
function rotatePoint(point: Point, turn: number): Point {
  const [x, y] = point;
  if (turn === 90) {
    return [1 - y, x];
  }
  if (turn === 180) {
    return [1 - x, 1 - y];
  }
  if (turn === 270) {
    return [y, 1 - x];
  }
  return [x, y];
}

/** 显示坐标 → 原图坐标（保存给后端时使用）。 */
function unrotatePoint(point: Point, turn: number): Point {
  const [x, y] = point;
  if (turn === 90) {
    return [y, 1 - x];
  }
  if (turn === 180) {
    return [1 - x, 1 - y];
  }
  if (turn === 270) {
    return [1 - y, x];
  }
  return [x, y];
}

function sourceCorners(): Point[] {
  const source =
    props.report?.corners?.length === 4
      ? props.report.corners
      : props.report?.detected_corners?.length === 4
        ? props.report.detected_corners
        : null;
  if (!source) {
    return fullCorners();
  }
  return source.map((point): Point => {
    const original: Point = [clamp(Number(point[0])), clamp(Number(point[1]))];
    return rotatePoint(original, rotation.value);
  });
}

function reset(): void {
  corners.value = sourceCorners();
  error.value = '';
}

watch(
  () =>
    [
      props.open,
      props.file?.id,
      props.report?.corners,
      rotation.value,
    ] as const,
  ([open]) => {
    if (open) {
      reset();
      void nextTick(() => loadImage());
    } else {
      cleanupDrag();
    }
  },
  { immediate: true, flush: 'post' },
);

onBeforeUnmount(() => {
  cleanupDrag();
});

function loadImage(): void {
  imageReady.value = false;
  imageError.value = '';
  const source = imageUrl.value;
  if (!source) {
    return;
  }
  const image = new Image();
  image.onload = () => {
    drawImage(image);
    imageReady.value = true;
  };
  image.onerror = () => {
    imageError.value = '原图加载失败，请稍后重试。';
  };
  image.src = source;
}

function drawImage(image: HTMLImageElement): void {
  const canvas = canvasRef.value;
  if (!canvas) {
    return;
  }
  const width = image.naturalWidth || image.width;
  const height = image.naturalHeight || image.height;
  if (!width || !height) {
    return;
  }
  const turn = rotation.value;
  const rotatedWidth = turn === 90 || turn === 270 ? height : width;
  const rotatedHeight = turn === 90 || turn === 270 ? width : height;
  const scale = Math.min(1, 1600 / Math.max(rotatedWidth, rotatedHeight));
  canvas.width = Math.max(1, Math.round(rotatedWidth * scale));
  canvas.height = Math.max(1, Math.round(rotatedHeight * scale));
  const context = canvas.getContext('2d');
  if (!context) {
    return;
  }
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.save();
  context.scale(scale, scale);
  if (turn === 90) {
    context.translate(height, 0);
    context.rotate(Math.PI / 2);
  } else if (turn === 180) {
    context.translate(width, height);
    context.rotate(Math.PI);
  } else if (turn === 270) {
    context.translate(0, width);
    context.rotate(-Math.PI / 2);
  }
  context.drawImage(image, 0, 0, width, height);
  context.restore();
}

function cleanupDrag(): void {
  dragging.value = null;
  if (moveHandler) {
    window.removeEventListener('pointermove', moveHandler);
    moveHandler = null;
  }
  if (upHandler) {
    window.removeEventListener('pointerup', upHandler);
    upHandler = null;
  }
}

function startDrag(index: number, event: PointerEvent): void {
  event.preventDefault();
  event.stopPropagation();
  cleanupDrag();
  dragging.value = index;
  moveHandler = (moveEvent: PointerEvent) => onDragMove(moveEvent);
  upHandler = () => cleanupDrag();
  window.addEventListener('pointermove', moveHandler);
  window.addEventListener('pointerup', upHandler, { once: true });
}

function onDragMove(event: PointerEvent): void {
  if (dragging.value === null || !editorRef.value) {
    return;
  }
  const rect = editorRef.value.getBoundingClientRect();
  if (!rect.width || !rect.height) {
    return;
  }
  const x = clamp((event.clientX - rect.left) / rect.width);
  const y = clamp((event.clientY - rect.top) / rect.height);
  const index = dragging.value;
  corners.value = corners.value.map((point, position) =>
    position === index ? [x, y] : point,
  );
}

function cornerStyle(point: Point): Record<string, string> {
  return {
    left: `${point[0] * 100}%`,
    top: `${point[1] * 100}%`,
  };
}

function validCorners(points: number[][]): boolean {
  if (points.length !== 4) {
    return false;
  }
  const signs: number[] = [];
  for (let index = 0; index < 4; index += 1) {
    const [ax, ay] = points[index];
    const [bx, by] = points[(index + 1) % 4];
    const [cx, cy] = points[(index + 2) % 4];
    signs.push((bx - ax) * (cy - by) - (by - ay) * (cx - bx));
  }
  return (
    signs.every((value) => value > 0) || signs.every((value) => value < 0)
  );
}

async function save(): Promise<void> {
  if (!props.file || saving.value) {
    return;
  }
  if (!validCorners(corners.value)) {
    error.value = '四个角不能交叉，请按左上、右上、右下、左下的顺序拖动。';
    return;
  }
  saving.value = true;
  error.value = '';
  try {
    // 编辑器显示的是“当前打印方向”下的图，后端仍按原图坐标保存四角。
    const originalCorners = corners.value.map(
      (point): Point => unrotatePoint(point, rotation.value),
    );
    await api.patchImageAdjustment(props.file.id, {
      crop: 'auto',
      corners: originalCorners,
    });
    emit('saved');
    emit('close');
  } catch (value) {
    error.value = value instanceof Error ? value.message : String(value);
  } finally {
    saving.value = false;
  }
}

async function clearManual(): Promise<void> {
  if (!props.file || saving.value) {
    return;
  }
  saving.value = true;
  error.value = '';
  try {
    await api.patchImageAdjustment(props.file.id, {
      crop: 'auto',
      corners: [],
    });
    emit('saved');
    emit('close');
  } catch (value) {
    error.value = value instanceof Error ? value.message : String(value);
  } finally {
    saving.value = false;
  }
}

function close(): void {
  emit('close');
}
</script>

<template>
  <Teleport to="body">
    <Transition name="corners-modal">
      <div v-if="open && file" class="overlay" @click.self="close">
        <section class="modal" role="dialog" aria-modal="true" aria-label="手动四角">
          <header class="modal-head">
            <div>
              <p class="eyebrow">手动裁边</p>
              <h2>拖动四个角贴住纸张边缘</h2>
              <p class="sub">
                可以是不规则四边形，不要求矩形；按左上 → 右上 → 右下 → 左下拖动。
                <template v-if="rotation">
                  当前已按打印方向旋转 {{ rotation }}° 显示，直接在正向页面上框选即可。
                </template>
              </p>
            </div>
            <button type="button" class="icon-button" aria-label="关闭" @click="close">
              ×
            </button>
          </header>

          <p v-if="error" class="error-line">{{ error }}</p>

          <div class="editor-wrap">
            <div ref="editorRef" class="editor" :class="{ loading: !imageReady }">
              <canvas ref="canvasRef" class="page-canvas" v-show="imageReady"></canvas>
              <div v-if="!imageReady" class="canvas-state">
                {{ imageError || '正在加载原图…' }}
              </div>
              <template v-if="imageReady">
                <svg class="lines" viewBox="0 0 100 100" preserveAspectRatio="none">
                  <polygon :points="polygonPoints" />
                </svg>
                <button
                  v-for="(point, index) in corners"
                  :key="index"
                  type="button"
                  class="handle"
                  :class="{ active: dragging === index }"
                  :style="cornerStyle(point)"
                  :aria-label="`第 ${index + 1} 个角`"
                  @pointerdown="startDrag(index, $event)"
                ></button>
              </template>
            </div>
          </div>

          <footer class="modal-foot">
            <div class="foot-actions">
              <button type="button" class="text-button" :disabled="saving" @click="reset">
                用检测到的四角
              </button>
              <button
                type="button"
                class="text-button"
                :disabled="saving || !hasManualCorners"
                @click="clearManual"
              >
                恢复自动
              </button>
            </div>
            <div class="foot-actions">
              <button type="button" class="ghost-button" :disabled="saving" @click="close">
                取消
              </button>
              <button type="button" class="save-button" :disabled="saving" @click="save">
                <LoadingSpinner v-if="saving" :size="16" label="正在保存四角" />
                <span v-else>保存并预览</span>
              </button>
            </div>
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
  z-index: 96;
  display: grid;
  place-items: center;
  padding: 18px;
  background: rgba(16, 42, 72, 0.52);
  backdrop-filter: blur(2px);
}

.modal {
  width: min(1040px, 96vw);
  max-height: 94vh;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 18px 20px;
  border-radius: 16px;
  background: #fbfdff;
  box-shadow: 0 24px 70px rgba(12, 45, 90, 0.32);
}

.modal-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.eyebrow {
  margin: 0 0 4px;
  font-size: 11px;
  letter-spacing: 0.18em;
  color: #4a80c0;
  font-weight: 600;
}

.modal-head h2 {
  margin: 0;
  font-size: 20px;
  color: #143253;
}

.sub {
  margin: 5px 0 0;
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

.error-line {
  margin: 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: #fff1f0;
  border: 1px solid #f3c9c4;
  color: #b0392c;
  font-size: 12.5px;
}

.editor-wrap {
  min-height: 0;
  display: flex;
  justify-content: center;
  overflow: auto;
}

.editor {
  position: relative;
  display: inline-block;
  line-height: 0;
  user-select: none;
  touch-action: none;
}

.editor.loading {
  width: 320px;
  height: 220px;
}

.page-canvas {
  display: block;
  max-width: 100%;
  max-height: 66vh;
  width: auto;
  height: auto;
  border-radius: 4px;
}

.canvas-state {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  border-radius: 8px;
  background: #eef5ff;
  color: #7089a3;
  font-size: 13px;
  line-height: 1.5;
}

.lines {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
  overflow: visible;
}

.lines polygon {
  fill: rgba(47, 124, 246, 0.08);
  stroke: #2f7cf6;
  stroke-width: 0.35;
  vector-effect: non-scaling-stroke;
}

.handle {
  position: absolute;
  width: 24px;
  height: 24px;
  margin: 0;
  padding: 0;
  border: 2px solid #2f7cf6;
  border-radius: 50%;
  background: #fff;
  box-shadow: 0 2px 8px rgba(20, 70, 140, 0.35);
  transform: translate(-50%, -50%);
  cursor: grab;
  touch-action: none;
}

.handle.active {
  cursor: grabbing;
  background: #2f7cf6;
  border-color: #fff;
}

.modal-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-top: 2px;
}

.foot-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}

.text-button {
  border: none;
  background: transparent;
  padding: 0;
  color: #5f7f9f;
  font-size: 12.5px;
  cursor: pointer;
}

.text-button:disabled,
.ghost-button:disabled,
.save-button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.ghost-button {
  height: 38px;
  padding: 0 18px;
  border: 1px solid #d7e5f5;
  border-radius: 9px;
  background: #fff;
  color: #4b6f92;
  font-size: 13px;
  cursor: pointer;
}

.save-button {
  height: 40px;
  min-width: 132px;
  padding: 0 22px;
  border: none;
  border-radius: 9px;
  background: #2f7cf6;
  color: #fff;
  font-size: 14px;
  font-weight: 700;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.corners-modal-enter-active,
.corners-modal-leave-active {
  transition: opacity 0.18s ease;
}

.corners-modal-enter-from,
.corners-modal-leave-to {
  opacity: 0;
}

@media (max-width: 640px) {
  .modal {
    padding: 14px;
  }

  .modal-foot {
    flex-direction: column;
    align-items: stretch;
  }

  .foot-actions {
    justify-content: space-between;
  }
}
</style>
