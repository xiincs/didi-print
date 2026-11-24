<script setup lang="ts">
import { ref } from 'vue';
import { useAppStore } from '../stores/app';

const store = useAppStore();
const text = ref('');

const chips = ['打印最新', '打印两份', '状态', '帮助'];

async function send(message: string): Promise<void> {
  if (!message.trim() || store.loading) {
    return;
  }
  text.value = '';
  await store.sendMessage(message);
}

function onEnter(event: KeyboardEvent): void {
  if (event.isComposing) {
    return;
  }
  event.preventDefault();
  void send(text.value);
}
</script>

<template>
  <section class="command-bar">
    <div class="chips">
      <button v-for="chip in chips" :key="chip" type="button" class="chip" @click="send(chip)">
        {{ chip }}
      </button>
    </div>
    <div class="input-row">
      <input
        v-model="text"
        type="text"
        maxlength="2000"
        placeholder="也可以直接说：打印两份 / 打印《静夜思》注音版"
        :disabled="store.loading"
        @keydown.enter="onEnter"
      />
      <button type="button" class="send" :disabled="store.loading || !text.trim()" @click="send(text)">
        {{ store.loading ? '处理中…' : '发送' }}
      </button>
    </div>
    <p v-if="store.error" class="error">{{ store.error }}</p>
    <p v-else class="tip">小提示：打印前一定会先让你确认，不会直接出纸。</p>
  </section>
</template>

<style scoped>
.command-bar {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 18px;
  border-radius: 20px;
  border: 1px solid rgba(90, 150, 225, 0.16);
  background: rgba(255, 255, 255, 0.88);
}

.chips {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.chip {
  border: 1px solid #e1ecf9;
  background: #f7fbff;
  color: #53718f;
  border-radius: 999px;
  padding: 6px 12px;
  font-size: 12px;
  cursor: pointer;
}

.chip:hover {
  border-color: #b9d6fb;
  color: #2f7cf6;
}

.input-row {
  display: flex;
  gap: 10px;
}

.input-row input {
  flex: 1;
  min-width: 0;
  height: 44px;
  border: 1.5px solid #e0ebf7;
  border-radius: 12px;
  background: #fbfdff;
  padding: 0 14px;
  font-size: 14px;
  color: #1d3853;
  outline: none;
}

.input-row input:focus {
  border-color: #9fc8fb;
}

.send {
  min-width: 90px;
  border: none;
  border-radius: 12px;
  background: linear-gradient(135deg, #3182f6, #1f6fed);
  color: #fff;
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
}

.send:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.tip {
  margin: 0;
  font-size: 11.5px;
  color: #93a8bd;
}

.error {
  margin: 0;
  font-size: 12px;
  color: #c0392b;
}
</style>
