<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import type { FileItem } from '../types';
import LoadingSpinner from './LoadingSpinner.vue';

const props = defineProps<{
  open: boolean;
  images: FileItem[];
  busy?: boolean;
}>();

const emit = defineEmits<{
  close: [];
  print: [ids: string[]];
  review: [];
}>();

const MAX_PRINT_IMAGES = 20;

const selected = ref<string[]>([]);
const limitHint = ref(false);
const selectedSet = computed(() => new Set(selected.value));
const groupKey = computed(() => props.images[0]?.group_key ?? null);
const analyzedCount = computed(
  () => props.images.filter((image) => image.image?.analyzed).length,
);
const attentionCount = computed(
  () => props.images.filter((image) => image.image?.needs_attention).length,
);
function isWorking(image: FileItem): boolean {
  const info = image.image;
  return (
    info?.mode !== 'original' &&
    (info?.ai_status === 'queued' ||
      info?.ai_status === 'reviewing' ||
      info?.ai_status === 'optimizing')
  );
}
const workingCount = computed(
  () => props.images.filter(isWorking).length,
);
const workingActivity = computed(() => {
  const active = [...props.images]
    .reverse()
    .find((image) => isWorking(image) && image.image?.activity?.trim());
  return active?.image?.activity?.trim() || 'AI 正在整理图片';
});
const allSelected = computed(
  () => props.images.length > 0 && selected.value.length === props.images.length,
);

function resetSelection(): void {
  selected.value = props.images.slice(0, MAX_PRINT_IMAGES).map((image) => image.id);
  limitHint.value = props.images.length > MAX_PRINT_IMAGES;
}

function toggle(id: string): void {
  if (selectedSet.value.has(id)) {
    selected.value = selected.value.filter((item) => item !== id);
    return;
  }
  if (selected.value.length >= MAX_PRINT_IMAGES) {
    limitHint.value = true;
    return;
  }
  selected.value = [...selected.value, id];
}

function toggleAll(): void {
  if (allSelected.value) {
    selected.value = [];
    return;
  }
  selected.value = props.images.slice(0, MAX_PRINT_IMAGES).map((image) => image.id);
  limitHint.value = props.images.length > MAX_PRINT_IMAGES;
}

function submit(): void {
  if (!selected.value.length || props.busy) {
    return;
  }
  const ids = props.images
    .filter((image) => selectedSet.value.has(image.id))
    .map((image) => image.id);
  emit('print', ids);
}

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    emit('close');
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) {
      resetSelection();
      document.body.style.overflow = 'hidden';
      window.addEventListener('keydown', onKeydown);
    } else {
      document.body.style.overflow = '';
      window.removeEventListener('keydown', onKeydown);
    }
  },
);

onBeforeUnmount(() => {
  document.body.style.overflow = '';
  window.removeEventListener('keydown', onKeydown);
});
</script>

<template>
  <Teleport to="body">
    <Transition name="collection-modal">
      <div v-if="open" class="overlay" @click.self="emit('close')">
        <section class="modal" role="dialog" aria-modal="true" aria-label="图片集">
          <header class="modal-head">
            <div>
              <h2>图片集</h2>
              <p>同一批收到的 {{ images.length }} 张图片，可多选后一起打印。</p>
              <p v-if="groupKey" class="source-line">同一批收到的图片。</p>
              <p v-if="analyzedCount" class="image-summary">
                AI 已识别 {{ analyzedCount }} 张
                <template v-if="attentionCount">
                  · {{ attentionCount }} 张建议看看
                </template>
              </p>
              <p v-if="workingCount" class="ai-progress">
                <LoadingSpinner :size="12" label="AI 正在整理图片" />
                还有 {{ workingCount }} 张在整理：{{ workingActivity }}
              </p>
            </div>
            <button type="button" class="icon-button" aria-label="关闭" @click="emit('close')">
              ×
            </button>
          </header>

          <div class="toolbar">
            <button type="button" class="link-button" @click="toggleAll">
              {{ allSelected ? '取消全选' : '全选' }}
            </button>
            <span class="selected-count">已选 {{ selected.length }} 张</span>
            <span v-if="limitHint" class="limit-hint">一次最多打印 20 张</span>
            <button type="button" class="review-button" @click="emit('review')">
              检查图片
            </button>
          </div>

          <div class="image-grid">
            <button
              v-for="(image, index) in images"
              :key="image.id"
              type="button"
              class="tile"
              :class="{ selected: selectedSet.has(image.id) }"
              :title="image.name"
              @click="toggle(image.id)"
            >
              <img :src="image.thumbnail_url" :alt="image.name" loading="lazy" />
              <span class="order">{{ index + 1 }}</span>
              <span
                v-if="image.image?.needs_attention"
                class="attention-mark"
                title="这张图片建议看看"
                aria-hidden="true"
              >
                !
              </span>
              <span v-if="selectedSet.has(image.id)" class="check" aria-hidden="true">✓</span>
            </button>
          </div>

          <footer class="modal-foot">
            <button type="button" class="ghost-button" @click="emit('close')">取消</button>
            <button
              type="button"
              class="print-button"
              :disabled="!selected.length || busy"
              @click="submit"
            >
              <LoadingSpinner v-if="busy" :size="16" label="正在提交打印" />
              {{ busy ? '正在提交…' : `打印选中 ${selected.length} 张` }}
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
  z-index: 80;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(16, 42, 72, 0.42);
  backdrop-filter: blur(2px);
}

.modal {
  width: min(920px, 94vw);
  max-height: 88vh;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 20px 22px;
  border-radius: 16px;
  background: #fbfdff;
  box-shadow: 0 24px 70px rgba(12, 45, 90, 0.28);
}

.modal-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.modal-head h2 {
  margin: 0;
  font-size: 20px;
  color: #143253;
}

.modal-head p {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: #7089a3;
}

.source-line {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 8px;
}

.image-summary {
  color: #3f7f62;
}

.modal-head .ai-progress {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  color: #2f6fd0;
}

.accept-button {
  border: 1px solid #cfe2fa;
  border-radius: 999px;
  padding: 2px 10px;
  background: #f2f8ff;
  color: #2f7cf6;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}

.accept-button:hover {
  border-color: #a9cdf8;
  background: #e8f2ff;
}

.accept-button.active {
  border-color: #b7e6cf;
  background: #eefbf4;
  color: #1f8f5f;
}

.icon-button {
  width: 32px;
  height: 32px;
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

.toolbar {
  display: flex;
  align-items: center;
  gap: 14px;
  min-height: 28px;
}

.link-button {
  border: none;
  background: transparent;
  color: #2f7cf6;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  padding: 0;
}

.selected-count {
  font-size: 12.5px;
  color: #5f7f9f;
}

.limit-hint {
  font-size: 12px;
  color: #c0392b;
}

.review-button {
  margin-left: auto;
  height: 30px;
  padding: 0 12px;
  border: 1px solid #cfe2fa;
  border-radius: 7px;
  background: #f2f8ff;
  color: #2f7cf6;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
}

.review-button:hover {
  border-color: #a9cdf8;
  background: #e8f2ff;
}

.attention-mark {
  position: absolute;
  top: 6px;
  left: 6px;
  z-index: 3;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: #e8a33a;
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  box-shadow: 0 1px 4px rgba(160, 100, 20, 0.3);
}

.image-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(132px, 1fr));
  align-items: start;
  gap: 10px;
  overflow-y: auto;
  padding: 4px;
  min-height: 180px;
}

.tile {
  position: relative;
  border: 2px solid transparent;
  border-radius: 9px;
  padding: 0;
  overflow: hidden;
  background: #eef5ff;
  cursor: pointer;
  line-height: 0;
}

.tile.selected {
  border-color: #2f7cf6;
  box-shadow: 0 0 0 2px rgba(47, 124, 246, 0.16);
}

/* 图片集按照片原比例展示，不裁切。 */
.tile img {
  width: 100%;
  height: auto;
  object-fit: contain;
  display: block;
}

.order {
  position: absolute;
  left: 6px;
  bottom: 6px;
  min-width: 20px;
  padding: 1px 6px;
  border-radius: 999px;
  background: rgba(16, 42, 72, 0.6);
  color: #fff;
  font-size: 11px;
  line-height: 1.6;
}

.check {
  position: absolute;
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

.modal-foot {
  display: flex;
  justify-content: flex-end;
  align-items: center;
  gap: 12px;
  padding-top: 2px;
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

.print-button {
  height: 40px;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 0 22px;
  border: none;
  border-radius: 9px;
  background: #22b573;
  color: #fff;
  font-size: 14px;
  font-weight: 700;
  cursor: pointer;
}

.print-button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.collection-modal-enter-active,
.collection-modal-leave-active {
  transition: opacity 0.18s ease;
}

.collection-modal-enter-active .modal,
.collection-modal-leave-active .modal {
  transition: transform 0.18s ease;
}

.collection-modal-enter-from,
.collection-modal-leave-to {
  opacity: 0;
}

.collection-modal-enter-from .modal,
.collection-modal-leave-to .modal {
  transform: translateY(10px) scale(0.98);
}
</style>
