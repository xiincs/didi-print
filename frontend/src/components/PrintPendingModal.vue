<script setup lang="ts">
import { computed } from 'vue';
import { useAppStore } from '../stores/app';
import LoadingSpinner from './LoadingSpinner.vue';

const store = useAppStore();
const pending = computed(() => store.pendingPrint);
const names = computed(() => {
  const list = pending.value?.names ?? [];
  const shown = list.slice(0, 4).join('、');
  return list.length > 4 ? `${shown} 等` : shown;
});
</script>

<template>
  <Teleport to="body">
    <Transition name="pending-fade">
      <div
        v-if="pending"
        class="pending-overlay"
        @click.self="store.cancelPendingPrint()"
      >
        <section
          class="pending-modal"
          role="dialog"
          aria-modal="true"
          aria-label="AI 正在整理图片"
        >
          <h2>AI 还在整理图片</h2>
          <p class="pending-sub">
            还有 {{ pending.count }} 张图片在整理<template v-if="names">：{{ names }}</template>。
          </p>
          <p class="pending-hint">
            等待整理完成再打印，效果会更好；也可以按当前效果直接打印。
          </p>

          <p v-if="store.pendingPrintWaiting" class="pending-progress">
            <LoadingSpinner :size="16" label="正在等待 AI 整理" />
            {{ store.pendingPrintProgress }}
          </p>
          <p v-else-if="store.loading" class="pending-progress">
            <LoadingSpinner :size="16" label="正在提交打印" />
            正在提交打印…
          </p>

          <footer class="pending-actions">
            <button
              type="button"
              class="pending-ghost"
              :disabled="store.pendingPrintWaiting || store.loading"
              @click="store.cancelPendingPrint()"
            >
              取消
            </button>
            <button
              type="button"
              class="pending-ghost"
              :disabled="store.pendingPrintWaiting || store.loading"
              @click="store.retryPendingPrint(true)"
            >
              直接打印当前效果
            </button>
            <button
              type="button"
              class="pending-primary"
              :disabled="store.pendingPrintWaiting || store.loading"
              @click="store.waitPendingPrint()"
            >
              等待优化
            </button>
          </footer>
        </section>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.pending-overlay {
  position: fixed;
  inset: 0;
  z-index: 120;
  display: grid;
  place-items: center;
  padding: 20px;
  background: rgba(16, 42, 72, 0.45);
  backdrop-filter: blur(2px);
}

.pending-modal {
  width: min(460px, 92vw);
  padding: 22px 24px;
  border-radius: 16px;
  background: #fbfdff;
  box-shadow: 0 24px 70px rgba(12, 45, 90, 0.3);
}

.pending-modal h2 {
  margin: 0;
  font-size: 20px;
  color: #143253;
}

.pending-sub {
  margin: 10px 0 0;
  font-size: 13.5px;
  color: #3c5f80;
  line-height: 1.6;
}

.pending-hint {
  margin: 6px 0 0;
  font-size: 12.5px;
  color: #7089a3;
  line-height: 1.6;
}

.pending-progress {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 14px 0 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: #eef5ff;
  color: #3f6f9f;
  font-size: 12.5px;
}

.pending-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 18px;
}

.pending-ghost,
.pending-primary {
  height: 38px;
  padding: 0 16px;
  border-radius: 8px;
  font-size: 13px;
  cursor: pointer;
}

.pending-ghost {
  border: 1px solid #dce8f6;
  background: #fff;
  color: #4b6f92;
}

.pending-primary {
  border: none;
  background: #22b573;
  color: #fff;
  font-weight: 700;
}

.pending-ghost:disabled,
.pending-primary:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.pending-fade-enter-active,
.pending-fade-leave-active {
  transition: opacity 0.18s ease;
}

.pending-fade-enter-from,
.pending-fade-leave-to {
  opacity: 0;
}
</style>
