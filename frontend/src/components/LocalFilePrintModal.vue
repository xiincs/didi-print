<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue';
import type { FileItem, PrintOptions } from '../types';
import FilePreview from './FilePreview.vue';
import LoadingSpinner from './LoadingSpinner.vue';
import PrintOptionsPanel from './PrintOptionsPanel.vue';

const props = defineProps<{
  open: boolean;
  file: FileItem | null;
  busy?: boolean;
}>();

const emit = defineEmits<{
  close: [];
  print: [options: PrintOptions];
}>();

function freshOptions(): PrintOptions {
  return {
    paper: 'A4',
    color: 'mono',
    duplex: 'simplex',
    copies: 1,
    fit: 'fit',
    orientation: 'portrait',
    page_range: null,
    reverse_order: false,
  };
}

const options = ref<PrintOptions>(freshOptions());

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    emit('close');
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) {
      options.value = freshOptions();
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

function submit(): void {
  if (!props.file || props.busy) {
    return;
  }
  emit('print', { ...options.value });
}
</script>

<template>
  <Teleport to="body">
    <Transition name="local-modal">
      <div v-if="open" class="overlay" @click.self="emit('close')">
        <section class="modal" role="dialog" aria-modal="true" aria-label="打印本机文件">
          <header class="modal-head">
            <div>
              <p class="eyebrow">本机文件</p>
              <h2>打印这个文件</h2>
              <p class="hint">
                {{ file?.name || '—' }}<template v-if="file"> · {{ file.size_mb }} MB</template>
                · 只在本机处理，不会传到网上
              </p>
            </div>
            <button type="button" class="icon-button" aria-label="关闭" @click="emit('close')">
              ×
            </button>
          </header>

          <div class="preview-shell">
            <FilePreview :file="file ?? undefined" :allow-adjust="false" />
          </div>

          <PrintOptionsPanel v-model="options" :file="file" />

          <footer class="modal-foot">
            <button type="button" class="ghost-button" @click="emit('close')">取消</button>
            <button
              type="button"
              class="print-button"
              :disabled="busy || !file"
              @click="submit"
            >
              <LoadingSpinner v-if="busy" :size="16" label="正在提交打印" />
              {{ busy ? '正在提交…' : '打印这个文件' }}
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
  z-index: 85;
  display: grid;
  place-items: center;
  padding: 20px;
  background: rgba(16, 42, 72, 0.42);
  backdrop-filter: blur(2px);
}

.modal {
  width: min(880px, 94vw);
  max-height: 92vh;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 18px 20px;
  border-radius: 16px;
  background: #fbfdff;
  box-shadow: 0 24px 70px rgba(12, 45, 90, 0.28);
  overflow-y: auto;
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

.hint {
  margin: 5px 0 0;
  font-size: 12.5px;
  color: #7089a3;
  line-height: 1.6;
  word-break: break-word;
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

.preview-shell {
  height: min(38vh, 340px);
  display: flex;
  min-height: 220px;
}

.preview-shell :deep(.preview-card) {
  flex: 1;
  min-height: 0;
}

.modal :deep(.options-card) {
  padding: 14px 16px;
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

.local-modal-enter-active,
.local-modal-leave-active {
  transition: opacity 0.18s ease;
}

.local-modal-enter-active .modal,
.local-modal-leave-active .modal {
  transition: transform 0.18s ease;
}

.local-modal-enter-from,
.local-modal-leave-to {
  opacity: 0;
}

.local-modal-enter-from .modal,
.local-modal-leave-to .modal {
  transform: translateY(10px) scale(0.98);
}
</style>
