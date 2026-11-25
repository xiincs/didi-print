<script setup lang="ts">
import { computed, ref } from 'vue';
import type { FileItem, PrintOptions } from '../types';
import { parsePageRange } from '../utils/pageRange';
import AppIcon from './AppIcon.vue';
import PagePickerModal from './PagePickerModal.vue';

defineProps<{ file?: FileItem | null }>();
const options = defineModel<PrintOptions>({ required: true });

const pagePickerOpen = ref(false);

const pageRange = computed<string | null>({
  get: () => options.value.page_range ?? null,
  set: (value) => {
    options.value = {
      ...options.value,
      page_range: value?.trim() ? value.trim() : null,
    };
  },
});

const reverseOrder = computed<boolean>({
  get: () => Boolean(options.value.reverse_order),
  set: (value) => {
    options.value = { ...options.value, reverse_order: value };
  },
});

const hasPageRange = computed(() => Boolean(options.value.page_range?.trim()));

const pageSelectionLabel = computed(() => {
  if (!hasPageRange.value) {
    return '点击选择页码';
  }
  const parsed = parsePageRange(options.value.page_range ?? '', null);
  return parsed.error || !parsed.pages.length
    ? '已设置页码'
    : `已选 ${parsed.pages.length} 页`;
});

const pageSelectionTitle = computed(() => {
  const base = hasPageRange.value
    ? options.value.page_range ?? ''
    : '默认打印全部页';
  return reverseOrder.value ? `${base}（倒序打印）` : base;
});

function changeCopies(delta: number): void {
  const next = Math.min(99, Math.max(1, options.value.copies + delta));
  options.value = { ...options.value, copies: next };
}

function setOrientation(value: 'portrait' | 'landscape'): void {
  options.value = { ...options.value, orientation: value };
}
</script>

<template>
  <section class="options-card">
    <header class="card-head">
      <span class="step">2</span>
      <h2>设置打印参数</h2>
    </header>

    <div class="option-grid main">
      <label class="field">
        <span>打印份数</span>
        <div class="stepper">
          <button type="button" aria-label="减少份数" @click="changeCopies(-1)">−</button>
          <strong>{{ options.copies }}</strong>
          <button type="button" aria-label="增加份数" @click="changeCopies(1)">＋</button>
        </div>
      </label>

      <div class="field page-field">
        <span>页码选择</span>
        <button
          type="button"
          class="page-picker-button"
          :title="pageSelectionTitle"
          @click="pagePickerOpen = true"
        >
          <AppIcon name="pages" :size="15" />
          <span class="page-picker-text">{{ pageSelectionLabel }}</span>
          <span
            class="page-picker-badge"
            :class="{ muted: hasPageRange && !reverseOrder }"
          >
            {{ reverseOrder ? '倒序' : hasPageRange ? '修改' : '全部' }}
          </span>
        </button>
      </div>

      <div class="field">
        <span>打印方向</span>
        <div class="segmented">
          <button
            type="button"
            :class="{ active: options.orientation === 'portrait' }"
            @click="setOrientation('portrait')"
          >
            纵向
          </button>
          <button
            type="button"
            :class="{ active: options.orientation === 'landscape' }"
            @click="setOrientation('landscape')"
          >
            横向
          </button>
        </div>
      </div>

      <label class="field">
        <span>页面缩放</span>
        <select v-model="options.fit">
          <option value="fit">适合纸张</option>
          <option value="actual">实际大小</option>
        </select>
      </label>
    </div>
  </section>

  <PagePickerModal
    v-model="pageRange"
    v-model:reverse="reverseOrder"
    :open="pagePickerOpen"
    :file="file"
    @close="pagePickerOpen = false"
  />
</template>

<style scoped>
.options-card {
  background: #fff;
  border: 1px solid rgba(90, 150, 225, 0.12);
  border-radius: 12px;
  padding: 16px 20px;
}

.card-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
}

.step {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: #2f7cf6;
  color: #fff;
  font-weight: 700;
  font-size: 13px;
}

.card-head h2 {
  margin: 0;
  font-size: 18px;
  color: #17324d;
}

.option-grid {
  display: grid;
  gap: 12px;
}

.option-grid.main {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.field {
  display: flex;
  flex-direction: column;
  gap: 7px;
  min-width: 0;
}

.field > span {
  font-size: 12px;
  color: #7089a3;
}

.field select,
.field input {
  height: 40px;
  border: 1.5px solid #e0ebf7;
  border-radius: 7px;
  padding: 0 10px;
  background: #fbfdff;
  color: #1d3853;
  font-size: 13px;
  outline: none;
  width: 100%;
  box-sizing: border-box;
}

.field select:focus,
.field input:focus {
  border-color: #9fc8fb;
}

.page-picker-button {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  height: 40px;
  padding: 0 10px;
  border: 1.5px solid #e0ebf7;
  border-radius: 7px;
  background: #fbfdff;
  color: #1d3853;
  font-size: 13px;
  text-align: left;
}

.page-picker-button:hover {
  border-color: #9fc8fb;
  background: #f5faff;
}

.page-picker-button > svg {
  flex: none;
  color: #2f7cf6;
}

.page-picker-text {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.page-picker-badge {
  flex: none;
  padding: 2px 7px;
  border-radius: 999px;
  background: #eef5ff;
  color: #2f7cf6;
  font-size: 11px;
  font-weight: 600;
}

.page-picker-badge.muted {
  background: #f2f6fb;
  color: #7f97b0;
}

/* 页码按钮所在格子较窄时，只压缩这个按钮，保持其他参数布局不变。 */
.page-field {
  container-type: inline-size;
}

@container (max-width: 175px) {
  .page-picker-button {
    gap: 6px;
    padding: 0 8px;
  }

  .page-picker-badge {
    display: none;
  }

  .page-picker-text {
    font-size: 12px;
  }
}

@container (max-width: 130px) {
  .page-picker-button {
    gap: 4px;
    padding: 0 5px;
  }

  .page-picker-button > svg {
    display: none;
  }

  .page-picker-text {
    font-size: 11px;
  }
}

@container (max-width: 100px) {
  .page-picker-button {
    padding: 0 3px;
  }
}

.stepper {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 40px;
  border: 1.5px solid #e0ebf7;
  border-radius: 7px;
  background: #fbfdff;
  padding: 0 6px;
}

.stepper button {
  width: 28px;
  height: 28px;
  border: none;
  border-radius: 6px;
  background: #eef5ff;
  color: #2f7cf6;
  font-size: 17px;
  cursor: pointer;
}

.stepper button:hover {
  background: #dfeeff;
}

.stepper strong {
  font-size: 15px;
  color: #17324d;
}

.segmented {
  display: flex;
  gap: 4px;
  height: 40px;
  padding: 3px;
  border-radius: 7px;
  background: #eef5ff;
}

.segmented button {
  flex: 1;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: #5f7f9f;
  font-size: 12.5px;
  cursor: pointer;
}

.segmented button.active {
  background: #2f7cf6;
  color: #fff;
  font-weight: 600;
}
</style>
