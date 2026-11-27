<script setup lang="ts">
import { computed } from 'vue';
import type { FileItem } from '../types';
import AppIcon from './AppIcon.vue';

const props = defineProps<{ images: FileItem[]; latest?: boolean }>();
const emit = defineEmits<{ open: [] }>();

const count = computed(() => props.images.length);
const preview = computed(() => [...props.images].slice(-3).reverse());
const needsAttention = computed(() =>
  props.images.some((image) => image.image?.needs_attention),
);

function isWorking(image: FileItem): boolean {
  const info = image.image;
  if (!info) {
    return false;
  }
  return (
    info.mode !== 'original' &&
    (info.ai_status === 'queued' ||
      info.ai_status === 'reviewing' ||
      info.ai_status === 'optimizing')
  );
}

const aiWorking = computed(() => props.images.some(isWorking));
// 多张同时整理时，优先显示最新一张正在做的事；没有进度时退回状态文案。
const aiWorkingText = computed(() => {
  const active = [...props.images]
    .reverse()
    .find((image) => isWorking(image) && image.image?.activity?.trim());
  if (active?.image?.activity) {
    return `AI ${active.image.activity.trim()}`;
  }
  if (props.images.some((image) => image.image?.ai_status === 'queued')) {
    return 'AI 排队等待整理';
  }
  return props.images.some((image) => image.image?.ai_status === 'optimizing')
    ? 'AI 整理中'
    : 'AI 识别中';
});

function stackStyle(index: number): Record<string, string> {
  return {
    transform: `translate(${index * 6}px, ${index * 5}px) rotate(${index * 2.5 - 2}deg)`,
    zIndex: String(10 - index),
  };
}

function hideImage(event: Event): void {
  const image = event.target as HTMLImageElement;
  image.style.visibility = 'hidden';
}
</script>

<template>
  <button type="button" class="collection-card" @click="emit('open')">
    <span class="stack">
      <img
        v-for="(image, index) in preview"
        :key="image.id"
        :src="image.thumbnail_url"
        :alt="image.name"
        class="stack-image"
        :class="{ 'stack-image-busy': isWorking(image) }"
        :style="stackStyle(index)"
        loading="lazy"
        @error="hideImage"
      />
      <span v-if="!preview.length" class="stack-empty">
        <AppIcon name="image" :size="30" />
      </span>
      <span v-if="aiWorking" class="ai-skeleton" aria-live="polite">
        <span class="ai-shimmer" aria-hidden="true"></span>
        <span class="ai-caption">{{ aiWorkingText }}</span>
      </span>
      <span v-if="props.latest" class="latest-mark">最新</span>
      <span
        v-if="needsAttention"
        class="attention-mark"
        :class="{ 'below-latest': props.latest }"
        title="这批图片里有需要看看的"
      >
        !
      </span>
      <span class="count-badge">{{ count }} 张</span>
    </span>
    <span class="name">图片集</span>
  </button>
</template>

<style scoped>
.collection-card {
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

.collection-card:hover {
  border-color: #b9d6fb;
}

.stack {
  position: relative;
  flex: 1;
  min-height: 70px;
  border-radius: 6px;
  overflow: hidden;
  background: linear-gradient(135deg, #f3f8ff, #e8f1fb);
}

.stack-image {
  position: absolute;
  inset: 8% 14% 8% 14%;
  width: 72%;
  height: 84%;
  object-fit: cover;
  border-radius: 5px;
  border: 1px solid rgba(255, 255, 255, 0.9);
  background: #fff;
  box-shadow: 0 2px 7px rgba(25, 70, 130, 0.16);
  transition: filter 0.25s ease, opacity 0.25s ease;
}

.stack-image-busy {
  filter: blur(1.5px) saturate(0.75);
  opacity: 0.55;
}

.ai-skeleton {
  position: absolute;
  inset: 0;
  z-index: 15;
  display: grid;
  place-items: center;
  overflow: hidden;
  border-radius: 6px;
  background: linear-gradient(
    135deg,
    rgba(244, 249, 255, 0.55),
    rgba(230, 240, 252, 0.4)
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
  animation: collection-shimmer 1.7s ease-in-out infinite;
}

.ai-caption {
  position: absolute;
  right: 56px;
  bottom: 6px;
  left: 6px;
  z-index: 21;
  display: -webkit-box;
  overflow: hidden;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  color: #164d8c;
  font-size: 11px;
  font-weight: 600;
  line-height: 1.4;
  text-align: left;
  text-shadow:
    0 1px 2px rgba(255, 255, 255, 0.98),
    0 0 5px rgba(255, 255, 255, 0.95),
    0 1px 10px rgba(255, 255, 255, 0.8);
  word-break: break-word;
}

@keyframes collection-shimmer {
  to {
    transform: translateX(120%);
  }
}

@media (prefers-reduced-motion: reduce) {
  .ai-shimmer {
    animation: none;
    opacity: 0.35;
  }
}

.stack-empty {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  color: #8aa0b5;
}

.latest-mark {
  position: absolute;
  top: 6px;
  left: 6px;
  z-index: 21;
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
  top: 6px;
  left: 6px;
  z-index: 20;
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
  top: 31px;
}

.count-badge {
  position: absolute;
  right: 6px;
  bottom: 6px;
  z-index: 20;
  padding: 2px 8px;
  border-radius: 999px;
  background: rgba(20, 70, 140, 0.76);
  color: #fff;
  font-size: 11px;
  font-weight: 700;
  line-height: 1.6;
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

@media (max-width: 900px) {
  .collection-card {
    height: auto;
  }

  .stack {
    flex: none;
    height: 88px;
  }
}
</style>
