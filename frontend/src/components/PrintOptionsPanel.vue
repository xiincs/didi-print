<script setup lang="ts">
import { computed } from 'vue';
import type { PrintOptions, PrinterCapabilities } from '../types';

const options = defineModel<PrintOptions>({ required: true });
const props = defineProps<{ capabilities?: PrinterCapabilities | null }>();

const canColor = computed(() => props.capabilities?.supports_color !== false);
const canDuplex = computed(() => props.capabilities?.supports_duplex !== false);
const hasWarnings = computed(() => !canColor.value || !canDuplex.value);

function changeCopies(delta: number): void {
  const next = Math.min(99, Math.max(1, options.value.copies + delta));
  options.value = { ...options.value, copies: next };
}
</script>

<template>
  <section class="options-card">
    <header class="card-head">
      <span class="step">2</span>
      <h2>设置打印参数</h2>
    </header>

    <div class="option-grid">
      <label class="field">
        <span>打印份数</span>
        <div class="stepper">
          <button type="button" aria-label="减少份数" @click="changeCopies(-1)">−</button>
          <strong>{{ options.copies }}</strong>
          <button type="button" aria-label="增加份数" @click="changeCopies(1)">＋</button>
        </div>
      </label>

      <label class="field">
        <span>纸张大小</span>
        <select v-model="options.paper">
          <option value="A4">A4</option>
          <option value="A5">A5</option>
        </select>
      </label>

      <label class="field">
        <span>颜色模式</span>
        <select v-model="options.color" :disabled="!canColor">
          <option value="mono">黑白</option>
          <option value="color" :disabled="!canColor">彩色</option>
        </select>
      </label>

      <label class="field">
        <span>单双面</span>
        <select v-model="options.duplex" :disabled="!canDuplex">
          <option value="simplex">单面</option>
          <option value="duplex" :disabled="!canDuplex">双面</option>
        </select>
      </label>

      <label class="field">
        <span>页面缩放</span>
        <select v-model="options.fit">
          <option value="fit">适合纸张</option>
          <option value="actual">实际大小</option>
        </select>
      </label>
    </div>

    <p v-if="hasWarnings" class="hint">
      打印机能力有限：{{ !canColor ? '不支持彩色' : '' }}{{ !canColor && !canDuplex ? '，' : '' }}{{
        !canDuplex ? '不支持自动双面' : ''
      }}。系统会自动使用安全设置。
    </p>
  </section>
</template>

<style scoped>
.options-card {
  background: rgba(255, 255, 255, 0.9);
  border: 1px solid rgba(90, 150, 225, 0.14);
  border-radius: 22px;
  padding: 22px;
  box-shadow: 0 12px 30px rgba(32, 90, 170, 0.08);
}

.card-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 18px;
}

.step {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: #eaf3ff;
  color: #2f7cf6;
  font-weight: 700;
  font-size: 14px;
}

.card-head h2 {
  margin: 0;
  font-size: 18px;
  color: #17324d;
}

.option-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 16px;
}

.field {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.field > span {
  font-size: 12.5px;
  color: #7089a3;
}

.field select {
  height: 44px;
  border: 1.5px solid #e0ebf7;
  border-radius: 12px;
  padding: 0 12px;
  background: #fbfdff;
  color: #1d3853;
  font-size: 14px;
  outline: none;
}

.field select:focus {
  border-color: #9fc8fb;
}

.field select:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.stepper {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 44px;
  border: 1.5px solid #e0ebf7;
  border-radius: 12px;
  background: #fbfdff;
  padding: 0 6px;
}

.stepper button {
  width: 32px;
  height: 32px;
  border: none;
  border-radius: 9px;
  background: #eef5ff;
  color: #2f7cf6;
  font-size: 18px;
  cursor: pointer;
}

.stepper button:hover {
  background: #dfeeff;
}

.stepper strong {
  font-size: 17px;
  color: #17324d;
}

.hint {
  margin: 16px 0 0;
  font-size: 12px;
  color: #b17a27;
  background: #fff9ec;
  border-radius: 10px;
  padding: 9px 12px;
}

@media (max-width: 1100px) {
  .option-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 620px) {
  .option-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>
