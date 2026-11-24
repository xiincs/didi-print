<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import type { FileItem } from '../types';
import { api } from '../api/client';
import AppIcon from './AppIcon.vue';
import LoadingSpinner from './LoadingSpinner.vue';

const props = defineProps<{ file?: FileItem }>();

const page = ref(1);
const pageCount = ref(0);
const loading = ref(false);
const error = ref('');
let requestSeq = 0;

watch(
  () => props.file?.id,
  () => {
    void loadPages();
  },
  { immediate: true },
);

async function loadPages(): Promise<void> {
  const file = props.file;
  page.value = 1;
  pageCount.value = 0;
  error.value = '';
  if (!file) {
    return;
  }
  const seq = ++requestSeq;
  loading.value = true;
  try {
    const info = await api.filePages(file.id);
    if (seq !== requestSeq) {
      return;
    }
    pageCount.value = info.page_count;
  } catch (value) {
    if (seq === requestSeq) {
      error.value = value instanceof Error ? value.message : String(value);
    }
  } finally {
    if (seq === requestSeq) {
      loading.value = false;
    }
  }
}

const pageSrc = computed(() =>
  props.file ? api.filePageUrl(props.file.id, page.value) : '',
);
const canPrev = computed(() => page.value > 1);
const canNext = computed(() => page.value < pageCount.value);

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
  error.value = '这一页预览打不开，请重试。';
}

const summary = computed(() => {
  if (!props.file) {
    return '';
  }
  const pages = pageCount.value || props.file.pages;
  const prefix = pages ? `${pages} 页 · ` : '';
  return `${prefix}${props.file.size_mb} MB`;
});
</script>

<template>
  <section class="preview-card">
    <header class="card-head">
      <h2>文件预览</h2>
      <span v-if="pageCount > 1" class="page-pill">{{ page }} / {{ pageCount }}</span>
    </header>

    <div v-if="props.file" class="preview-body">
      <div class="canvas">
        <img
          v-if="!loading && !error && pageCount > 0"
          :src="pageSrc"
          :alt="`${props.file.name} 第 ${page} 页`"
          @error="onImageError"
        />
        <div v-else class="placeholder">
          <LoadingSpinner v-if="loading" :size="30" label="正在加载预览" />
          <AppIcon v-else name="file" :size="46" />
          <p v-if="loading">
            {{ props.file.kind === 'word' ? '正在转换 Word 预览…' : '正在加载预览…' }}
          </p>
          <p v-else-if="error">{{ error }}</p>
          <p v-else>预览暂时打不开</p>
        </div>
      </div>

      <div v-if="pageCount > 1" class="page-nav">
        <button type="button" :disabled="!canPrev" @click="prevPage">‹ 上一页</button>
        <span>{{ page }} / {{ pageCount }}</span>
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
  margin-bottom: 10px;
}

.card-head h2 {
  margin: 0;
  font-size: 18px;
  color: #17324d;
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

.canvas {
  position: relative;
  flex: 1;
  min-height: 150px;
  border-radius: 8px;
  background: #f1f6fd;
  display: grid;
  place-items: center;
  overflow: hidden;
}

.canvas img {
  position: absolute;
  inset: 10px;
  width: calc(100% - 20px);
  height: calc(100% - 20px);
  object-fit: contain;
  border-radius: 0;
  background: transparent;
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
