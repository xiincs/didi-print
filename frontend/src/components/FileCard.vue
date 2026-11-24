<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import type { FileItem } from '../types';
import { formatTime } from '../utils/format';
import AppIcon from './AppIcon.vue';

const props = defineProps<{ file: FileItem; selected?: boolean }>();
const emit = defineEmits<{ select: [fileId: string] }>();
const imageFailed = ref(false);

watch(
  () => props.file.id,
  () => {
    imageFailed.value = false;
  },
);

const kindLabel = computed(() => {
  switch (props.file.kind) {
    case 'pdf':
      return 'PDF';
    case 'word':
      return 'W';
    case 'image':
      return '图';
    default:
      return '文件';
  }
});

const canShowImage = computed(
  () => (props.file.kind === 'pdf' || props.file.kind === 'image') && !imageFailed.value,
);

const meta = computed(() => {
  const pages = props.file.pages ? `${props.file.pages} 页 · ` : '';
  return `${pages}${props.file.size_mb} MB · ${formatTime(props.file.received_at)}`;
});
</script>

<template>
  <button
    type="button"
    class="file-card"
    :class="{ selected: props.selected }"
    @click="emit('select', props.file.id)"
  >
    <span v-if="props.selected" class="selected-mark">
      <AppIcon name="check" :size="15" />
    </span>
    <span class="thumb">
      <img
        v-if="canShowImage"
        :src="props.file.thumbnail_url"
        :alt="props.file.name"
        loading="lazy"
        @error="imageFailed = true"
      />
      <span v-else class="file-badge" :class="props.file.kind">{{ kindLabel }}</span>
    </span>
    <span class="name" :title="props.file.name">{{ props.file.name }}</span>
    <span class="meta">{{ meta }}</span>
  </button>
</template>

<style scoped>
.file-card {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 10px;
  min-width: 0;
  padding: 12px;
  border: 1.5px solid #e4eef9;
  border-radius: 18px;
  background: #fff;
  cursor: pointer;
  text-align: left;
  font: inherit;
  color: inherit;
  transition: border-color 0.18s ease, box-shadow 0.18s ease, transform 0.18s ease;
}

.file-card:hover {
  border-color: #b9d6fb;
  box-shadow: 0 10px 24px rgba(38, 106, 200, 0.1);
  transform: translateY(-1px);
}

.file-card.selected {
  border-color: #2f7cf6;
  box-shadow: 0 12px 26px rgba(47, 124, 246, 0.16);
}

.selected-mark {
  position: absolute;
  top: 9px;
  right: 9px;
  z-index: 2;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  color: #fff;
  background: #2f7cf6;
}

.thumb {
  height: 104px;
  border-radius: 12px;
  background: linear-gradient(150deg, #f3f8ff, #eaf3ff);
  display: grid;
  place-items: center;
  overflow: hidden;
}

.thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.file-badge {
  width: 58px;
  height: 66px;
  border-radius: 12px;
  display: grid;
  place-items: center;
  color: #fff;
  font-weight: 800;
  font-size: 19px;
  letter-spacing: 0.02em;
  box-shadow: 0 8px 18px rgba(31, 79, 145, 0.16);
}

.file-badge.pdf {
  background: linear-gradient(145deg, #ff7a7a, #ef4444);
}

.file-badge.word {
  background: linear-gradient(145deg, #5b9cff, #2b6fe4);
}

.file-badge.image {
  background: linear-gradient(145deg, #59cf9a, #239d6a);
}

.file-badge.other {
  background: linear-gradient(145deg, #a6b6c9, #70869e);
}

.name {
  font-size: 14px;
  font-weight: 600;
  color: #1b3550;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.meta {
  font-size: 12px;
  color: #849bb3;
}
</style>
