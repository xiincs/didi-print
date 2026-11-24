<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import type { FileItem } from '../types';
import AppIcon from './AppIcon.vue';

const props = defineProps<{ file?: FileItem }>();
const imageFailed = ref(false);

watch(
  () => props.file?.id,
  () => {
    imageFailed.value = false;
  },
);

const canShowImage = computed(
  () =>
    !!props.file &&
    (props.file.kind === 'pdf' || props.file.kind === 'image') &&
    !imageFailed.value,
);

const summary = computed(() => {
  if (!props.file) {
    return '';
  }
  const pages = props.file.pages ? `${props.file.pages} 页 · ` : '';
  return `${pages}${props.file.size_mb} MB`;
});
</script>

<template>
  <section class="preview-card">
    <header class="card-head">
      <h2>文件预览</h2>
      <span v-if="props.file" class="pill">{{ props.file.kind === 'word' ? '文档' : '预览' }}</span>
    </header>

    <div v-if="props.file" class="preview-body">
      <div class="canvas">
        <img
          v-if="canShowImage"
          :src="props.file.thumbnail_url"
          :alt="props.file.name"
          @error="imageFailed = true"
        />
        <div v-else class="placeholder">
          <AppIcon name="file" :size="54" />
          <p v-if="props.file.kind === 'word'">Word 文件转换后会显示预览</p>
          <p v-else>预览暂时打不开</p>
        </div>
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
  background: rgba(255, 255, 255, 0.88);
  border: 1px solid rgba(90, 150, 225, 0.14);
  border-radius: 22px;
  padding: 20px;
  box-shadow: 0 12px 30px rgba(32, 90, 170, 0.08);
  min-height: 100%;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 16px;
}

.card-head h2 {
  margin: 0;
  font-size: 18px;
  color: #17324d;
}

.pill {
  padding: 4px 10px;
  border-radius: 999px;
  background: #eef5ff;
  color: #2f7cf6;
  font-size: 11px;
  font-weight: 600;
}

.preview-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.canvas {
  min-height: 300px;
  max-height: 430px;
  border-radius: 16px;
  background: linear-gradient(150deg, #f3f8ff, #e7f1fe);
  display: grid;
  place-items: center;
  overflow: hidden;
  padding: 14px;
}

.canvas img {
  max-width: 100%;
  max-height: 400px;
  border-radius: 8px;
  box-shadow: 0 12px 28px rgba(23, 56, 100, 0.18);
  background: #fff;
}

.placeholder {
  color: #8aa3bd;
  text-align: center;
}

.placeholder p {
  margin: 10px 0 0;
  font-size: 13px;
}

.preview-meta {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.preview-meta strong {
  font-size: 14px;
  color: #1c3855;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.preview-meta span {
  font-size: 12px;
  color: #8299b1;
}

.empty {
  min-height: 300px;
  display: grid;
  place-items: center;
  align-content: center;
  gap: 10px;
  color: #96acc3;
  border: 1.5px dashed #dbe9f8;
  border-radius: 16px;
}

.empty p {
  margin: 0;
  font-size: 13px;
}
</style>
