<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import type { FileItem } from '../types';
import { formatTime } from '../utils/format';
import AppIcon from './AppIcon.vue';
import pdfIcon from '../assets/proto/icon_pdf.png';
import wordIcon from '../assets/proto/icon_word.png';

const props = defineProps<{ file: FileItem; selected?: boolean; latest?: boolean }>();
const emit = defineEmits<{ select: [fileId: string] }>();
const imageFailed = ref(false);

watch(
  () => props.file.id,
  () => {
    imageFailed.value = false;
  },
);

const iconSrc = computed(() => {
  if (props.file.kind === 'pdf') {
    return pdfIcon;
  }
  if (props.file.kind === 'word') {
    return wordIcon;
  }
  return '';
});

const canShowThumbnail = computed(
  () => props.file.kind === 'image' && !imageFailed.value,
);

const aiWorking = computed(() => {
  const image = props.file.image;
  const status = image?.ai_status;
  return (
    props.file.kind === 'image' &&
    image?.mode !== 'original' &&
    (status === 'queued' || status === 'reviewing' || status === 'optimizing')
  );
});

const aiWorkingText = computed(() =>
  props.file.image?.ai_status === 'optimizing' ? 'AI 整理中' : 'AI 识别中',
);

const sizeText = computed(() => {
  const pages = props.file.pages ? `${props.file.pages} 页 · ` : '';
  return `${pages}${props.file.size_mb} MB`;
});

const aiLabel = computed(() =>
  props.file.image?.hidden ? '非学习内容' : '',
);
</script>

<template>
  <button
    type="button"
    class="file-card"
    :class="{ selected: props.selected, hidden: props.file.image?.hidden }"
    @click="emit('select', props.file.id)"
  >
    <span v-if="props.latest" class="latest-mark">最新</span>
    <span v-if="props.selected" class="selected-mark">
      <AppIcon name="check" :size="14" />
    </span>
    <span
      v-if="props.file.kind === 'image' && props.file.image?.needs_attention"
      class="attention-mark"
      :class="{ 'below-latest': props.latest }"
      title="这张图片建议看看"
    >
      !
    </span>
    <span class="thumb" :class="{ 'ai-working': aiWorking }">
      <img
        v-if="canShowThumbnail"
        :src="props.file.thumbnail_url"
        :alt="props.file.name"
        loading="lazy"
        class="thumbnail"
        :class="{ 'thumbnail-busy': aiWorking }"
        @error="imageFailed = true"
      />
      <img
        v-else-if="iconSrc"
        :src="iconSrc"
        alt=""
        class="kind-icon"
      />
      <span v-else class="file-badge">文件</span>
      <span v-if="aiWorking" class="ai-skeleton" aria-hidden="true">
        <span class="ai-shimmer"></span>
        <span class="ai-pill">
          <span class="ai-pulse"></span>
          {{ aiWorkingText }}
        </span>
      </span>
    </span>
    <span class="name" :title="props.file.name">{{ props.file.name }}</span>
    <span v-if="aiLabel" class="ai-meta">{{ aiLabel }}</span>
    <span class="meta">{{ sizeText }}</span>
    <span class="meta">{{ formatTime(props.file.received_at) }}</span>
  </button>
</template>

<style scoped>
.file-card {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 2px;
  min-width: 0;
  height: 100%;
  padding: 8px 8px 9px;
  border: 1.5px solid #e6eef9;
  border-radius: 10px;
  background: #fff;
  cursor: pointer;
  text-align: left;
  font: inherit;
  color: inherit;
  transition: border-color 0.18s ease, filter 0.15s ease;
}

.file-card:hover {
  border-color: #b9d6fb;
}

.file-card.selected {
  border-color: #2f7cf6;
}

.selected-mark {
  position: absolute;
  top: 7px;
  right: 7px;
  z-index: 2;
  width: 21px;
  height: 21px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  color: #fff;
  background: #2f7cf6;
}

.latest-mark {
  position: absolute;
  top: 7px;
  left: 7px;
  z-index: 3;
  padding: 1px 7px;
  border-radius: 999px;
  color: #fff;
  background: #2f7cf6;
  font-size: 10px;
  font-weight: 700;
  line-height: 1.6;
  letter-spacing: 0.04em;
  box-shadow: 0 1px 4px rgba(30, 90, 180, 0.3);
}

.attention-mark {
  position: absolute;
  top: 7px;
  left: 7px;
  z-index: 2;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  color: #fff;
  background: #e8a33a;
  font-size: 12px;
  font-weight: 700;
  box-shadow: 0 1px 4px rgba(160, 100, 20, 0.3);
}

.attention-mark.below-latest {
  top: 32px;
}

.thumb {
  position: relative;
  flex: 1;
  min-height: 70px;
  border-radius: 6px;
  display: grid;
  place-items: center;
  overflow: hidden;
}

.thumbnail {
  width: 100%;
  height: 100%;
  object-fit: cover;
  border-radius: 6px;
  transition: filter 0.25s ease, opacity 0.25s ease;
}

.thumbnail-busy {
  filter: blur(1.5px) saturate(0.75);
  opacity: 0.55;
}

.ai-skeleton {
  position: absolute;
  inset: 0;
  z-index: 1;
  display: grid;
  place-items: center;
  overflow: hidden;
  border-radius: 6px;
  background: linear-gradient(
    135deg,
    rgba(244, 249, 255, 0.62),
    rgba(230, 240, 252, 0.45)
  );
  pointer-events: none;
}

.ai-shimmer {
  position: absolute;
  inset: 0;
  background: linear-gradient(
    100deg,
    transparent 25%,
    rgba(255, 255, 255, 0.8) 50%,
    transparent 75%
  );
  transform: translateX(-120%);
  animation: ai-card-shimmer 1.7s ease-in-out infinite;
}

.ai-pill {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 9px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.94);
  color: #2f6fd0;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1.5;
  white-space: nowrap;
  box-shadow: 0 2px 8px rgba(47, 124, 246, 0.18);
}

.ai-pulse {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #2f7cf6;
  animation: ai-card-pulse 1.2s ease-out infinite;
}

@keyframes ai-card-shimmer {
  to {
    transform: translateX(120%);
  }
}

@keyframes ai-card-pulse {
  0% {
    box-shadow: 0 0 0 0 rgba(47, 124, 246, 0.35);
  }
  70% {
    box-shadow: 0 0 0 7px rgba(47, 124, 246, 0);
  }
  100% {
    box-shadow: 0 0 0 0 rgba(47, 124, 246, 0);
  }
}

@media (prefers-reduced-motion: reduce) {
  .ai-shimmer {
    animation: none;
    opacity: 0.35;
  }

  .ai-pulse {
    animation: none;
  }
}

.kind-icon {
  width: 58px;
  height: 66px;
  object-fit: contain;
}

.file-badge {
  width: 54px;
  height: 62px;
  border-radius: 8px;
  display: grid;
  place-items: center;
  color: #fff;
  background: #8aa0b5;
  font-weight: 700;
  font-size: 13px;
}

.name {
  margin-top: 4px;
  font-size: 13px;
  font-weight: 600;
  color: #1b3550;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.meta {
  font-size: 11px;
  color: #8aa2ba;
  line-height: 1.3;
}

.ai-meta {
  font-size: 10.5px;
  color: #3f7f62;
  line-height: 1.3;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.file-card.hidden {
  opacity: 0.72;
}

.file-card.hidden .ai-meta {
  color: #8a6a3a;
}

@media (max-width: 900px) {
  .file-card {
    height: auto;
  }

  .thumb {
    flex: none;
    height: 88px;
  }
}
</style>
