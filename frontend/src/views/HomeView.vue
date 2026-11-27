<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { api } from '../api/client';
import AppIcon from '../components/AppIcon.vue';
import FileCard from '../components/FileCard.vue';
import FilePreview from '../components/FilePreview.vue';
import ImageCollectionCard from '../components/ImageCollectionCard.vue';
import ImageCollectionModal from '../components/ImageCollectionModal.vue';
import ImageReviewModal from '../components/ImageReviewModal.vue';
import LoadingSpinner from '../components/LoadingSpinner.vue';
import LocalFilePrintModal from '../components/LocalFilePrintModal.vue';
import PrintOptionsPanel from '../components/PrintOptionsPanel.vue';
import { useAppStore } from '../stores/app';
import type { FileItem, ImageReport, PrintOptions } from '../types';
import mascotArt from '../assets/proto/mascot.png';

const store = useAppStore();
const tab = ref<'recent' | 'doc' | 'image'>('recent');
const search = ref('');
// 「查看全部图片」的悬停说明：默认只显示 AI 判断为需要打印的图片。
const sourceHint = computed(() => {
  if (store.showAllImages) {
    return '正在显示全部图片，包含 AI 判断为非学习内容的其他图片。';
  }
  return store.hiddenImageCount
    ? `默认只显示需要打印的图片，另有 ${store.hiddenImageCount} 张其他图片。`
    : '默认只显示需要打印的图片。';
});

// 悬停提示挂到 body 上，避免被文件卡片里的 transform/z-index 元素遮挡。
const sourceTip = ref<{ right: number; top: number } | null>(null);

function showSourceTip(event: Event): void {
  const target = event.currentTarget as HTMLElement | null;
  if (!target) {
    return;
  }
  const rect = target.getBoundingClientRect();
  sourceTip.value = {
    right: window.innerWidth - rect.right,
    top: rect.bottom + 8,
  };
}

function hideSourceTip(): void {
  sourceTip.value = null;
}
const options = ref<PrintOptions>({
  paper: 'A4',
  color: 'mono',
  duplex: 'simplex',
  copies: 1,
  fit: 'fit',
  orientation: 'portrait',
  page_range: null,
  reverse_order: false,
});

onMounted(() => {
  void store.initialize();
});

const tabs = [
  { key: 'recent', label: '最近使用', icon: 'clock' },
  { key: 'doc', label: '文档', icon: 'file' },
  { key: 'image', label: '图片', icon: 'image' },
] as const;

const filteredFiles = computed<FileItem[]>(() => {
  const keyword = search.value.trim().toLowerCase();
  return store.files.filter((file) => {
    if (tab.value === 'doc' && file.kind !== 'pdf' && file.kind !== 'word') {
      return false;
    }
    if (tab.value === 'image' && file.kind !== 'image') {
      return false;
    }
    return !keyword || file.name.toLowerCase().includes(keyword);
  });
});

// 同一会话内，连续收到的图片在 2 分钟窗口内归为一组。
const IMAGE_GROUP_WINDOW_MS = 2 * 60 * 1000;

type GridEntry =
  | { type: 'file'; key: string; time: number; file: FileItem }
  | { type: 'collection'; key: string; time: number; images: FileItem[] };

function timeValue(file: FileItem): number {
  const value = Date.parse(file.received_at);
  return Number.isNaN(value) ? 0 : value;
}

function splitImageGroups(images: FileItem[]): FileItem[][] {
  const buckets = new Map<string, FileItem[]>();
  const keyless: FileItem[] = [];
  for (const image of images) {
    if (image.group_key) {
      const bucket = buckets.get(image.group_key);
      if (bucket) {
        bucket.push(image);
      } else {
        buckets.set(image.group_key, [image]);
      }
    } else {
      keyless.push(image);
    }
  }

  const groups: FileItem[][] = [];
  const collect = (bucket: FileItem[]): void => {
    const sorted = [...bucket].sort((a, b) => timeValue(a) - timeValue(b));
    let current: FileItem[] = [];
    let anchor = 0;
    for (const image of sorted) {
      const time = timeValue(image);
      if (!current.length) {
        current = [image];
        anchor = time;
        continue;
      }
      if (time - anchor <= IMAGE_GROUP_WINDOW_MS) {
        current.push(image);
      } else {
        groups.push(current);
        current = [image];
        anchor = time;
      }
    }
    if (current.length) {
      groups.push(current);
    }
  };

  for (const bucket of buckets.values()) {
    collect(bucket);
  }
  collect(keyless);
  return groups;
}

const gridEntries = computed<GridEntry[]>(() => {
  const entries: GridEntry[] = [];
  const images: FileItem[] = [];
  for (const file of filteredFiles.value) {
    if (file.kind === 'image') {
      images.push(file);
    } else {
      entries.push({ type: 'file', key: file.id, time: timeValue(file), file });
    }
  }

  for (const imagesInGroup of splitImageGroups(images)) {
    if (imagesInGroup.length >= 2) {
      entries.push({
        type: 'collection',
        key: `collection:${imagesInGroup[0].id}`,
        time: timeValue(imagesInGroup[imagesInGroup.length - 1]),
        images: imagesInGroup,
      });
    } else {
      const file = imagesInGroup[0];
      entries.push({ type: 'file', key: file.id, time: timeValue(file), file });
    }
  }

  entries.sort((a, b) => b.time - a.time || a.key.localeCompare(b.key));
  return entries;
});

const selected = computed(() => store.selectedFile);
const ready = computed(() => Boolean(selected.value));
const busy = computed(() => store.loading);

// AI 进度会频繁触发后台刷新；只在刷新持续一小会儿时才显示标题旁的小转圈，
// 避免列表每隔几秒闪一下。
const showFilesRefresh = ref(false);
let filesRefreshTimer: number | null = null;
watch(
  () => store.filesLoading,
  (loading) => {
    if (filesRefreshTimer !== null) {
      window.clearTimeout(filesRefreshTimer);
      filesRefreshTimer = null;
    }
    if (loading) {
      filesRefreshTimer = window.setTimeout(() => {
        showFilesRefresh.value = true;
        filesRefreshTimer = null;
      }, 400);
    } else {
      showFilesRefresh.value = false;
    }
  },
);

const toast = ref<{ text: string; tone: 'success' | 'error' } | null>(null);
let toastTimer: number | null = null;

function showToast(text: string, tone: 'success' | 'error'): void {
  if (toastTimer !== null) {
    window.clearTimeout(toastTimer);
  }
  toast.value = { text, tone };
  toastTimer = window.setTimeout(() => {
    toast.value = null;
    toastTimer = null;
  }, 3000);
}

onBeforeUnmount(() => {
  if (toastTimer !== null) {
    window.clearTimeout(toastTimer);
  }
  if (filesRefreshTimer !== null) {
    window.clearTimeout(filesRefreshTimer);
    filesRefreshTimer = null;
  }
});

interface PendingPrint {
  messages: string[];
  keys: string[];
  files: FileItem[];
  run: () => Promise<void>;
}

const warning = ref<PendingPrint | null>(null);
const acknowledged = new Set<string>();
const selectedImageInfo = computed(() => selected.value?.image ?? null);

async function collectConfirmIssues(
  ids: string[],
  known: FileItem[] = [],
): Promise<{ messages: string[]; keys: string[]; files: FileItem[] }> {
  const messages: string[] = [];
  const keys: string[] = [];
  const files: FileItem[] = [];
  for (const id of ids) {
    const file =
      store.files.find((item) => item.id === id) ??
      known.find((item) => item.id === id) ??
      collectionImages.value.find((item) => item.id === id);
    if (!file || file.kind !== 'image') {
      continue;
    }
    let report: ImageReport | null = null;
    try {
      report = await api.imageReport(id);
    } catch {
      report = null;
    }
    if (!report || report.mode !== 'auto') {
      continue;
    }
    const issues = report.issues.filter((issue) => issue.severity === 'confirm');
    if (!issues.length) {
      continue;
    }
    const key = `${id}:${report.revision}`;
    if (acknowledged.has(key)) {
      continue;
    }
    files.push(file);
    keys.push(key);
    for (const issue of issues) {
      messages.push(`${file.name}：${issue.message}`);
    }
  }
  return { messages, keys, files };
}

async function requestPrint(
  ids: string[],
  run: () => Promise<void>,
  known: FileItem[] = [],
): Promise<void> {
  const { messages, keys, files } = await collectConfirmIssues(ids, known);
  if (!messages.length) {
    await run();
    return;
  }
  warning.value = { messages, keys, files, run };
}

function closeWarning(): void {
  warning.value = null;
}

async function confirmWarning(): Promise<void> {
  const current = warning.value;
  if (!current) {
    return;
  }
  for (const key of current.keys) {
    acknowledged.add(key);
  }
  warning.value = null;
  await current.run();
}

function reviewWarning(): void {
  const current = warning.value;
  if (!current) {
    return;
  }
  const files = [...current.files];
  warning.value = null;
  openReview(files);
}

async function primaryAction(): Promise<void> {
  const target = selected.value;
  if (!target || busy.value) {
    return;
  }
  const printOptions: PrintOptions = {
    ...options.value,
    paper: 'A4',
    page_range: options.value.page_range?.trim() || null,
  };
  await requestPrint(
    [target.id],
    async () => {
      const error = await store.printFiles([target.id], printOptions);
      showToast(error ?? '已开始打印', error ? 'error' : 'success');
    },
    [target],
  );
}

const collectionImages = ref<FileItem[]>([]);
const collectionOpen = computed(() => collectionImages.value.length > 0);

const reviewFiles = ref<FileItem[]>([]);
const reviewOpen = computed(() => reviewFiles.value.length > 0);

// 弹窗打开期间后台 AI 仍在更新：把弹窗里的文件对象同步到最新 revision，
// 让 ImageReviewModal 能自动刷新状态和四角，而不是一直显示旧结果。
watch(
  () => store.files,
  (files) => {
    if (!files.length) {
      return;
    }
    const byId = new Map(files.map((file) => [file.id, file]));
    if (reviewFiles.value.length) {
      reviewFiles.value = reviewFiles.value.map(
        (file) => byId.get(file.id) ?? file,
      );
    }
    if (collectionImages.value.length) {
      collectionImages.value = collectionImages.value.map(
        (file) => byId.get(file.id) ?? file,
      );
    }
  },
);

function openReview(files: FileItem[]): void {
  const images = files.filter((file) => file.kind === 'image');
  if (images.length) {
    reviewFiles.value = images;
  }
}

function closeReview(): void {
  reviewFiles.value = [];
}

async function onReviewChanged(): Promise<void> {
  await store.loadFiles();
}

function openSelectedReview(): void {
  if (selected.value) {
    openReview([selected.value]);
  }
}

function reviewCollection(): void {
  // 保留图片集窗口：图片检查单盖在它上面，点“完成”后回到图片集。
  openReview([...collectionImages.value]);
}
function openCollection(images: FileItem[]): void {
  collectionImages.value = [...images];
}

function closeCollection(): void {
  collectionImages.value = [];
}

const LOCAL_FILE_ACCEPT = '.pdf,.doc,.docx,.jpg,.jpeg,.png,.heic,.heif,.webp';
const localFileInput = ref<HTMLInputElement | null>(null);
const localFile = ref<FileItem | null>(null);
const uploading = ref(false);
const localOpen = computed(() => localFile.value !== null);

function browseLocalFile(): void {
  if (uploading.value) {
    return;
  }
  localFileInput.value?.click();
}

async function onLocalFilePicked(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = '';
  if (!file) {
    return;
  }
  uploading.value = true;
  try {
    const item = await api.uploadFile(file);
    localFile.value = item;
    void store.loadFiles();
  } catch (error) {
    showToast(
      error instanceof Error ? error.message : '这个文件暂时打不开',
      'error',
    );
  } finally {
    uploading.value = false;
  }
}

function closeLocalFile(): void {
  localFile.value = null;
}

async function printLocalFile(printOptions: PrintOptions): Promise<void> {
  const target = localFile.value;
  if (!target || busy.value) {
    return;
  }
  const options: PrintOptions = {
    ...printOptions,
    paper: 'A4',
    page_range: printOptions.page_range?.trim() || null,
  };
  await requestPrint(
    [target.id],
    async () => {
      const error = await store.printFiles([target.id], options);
      if (!error) {
        localFile.value = null;
      }
      showToast(error ?? '已开始打印', error ? 'error' : 'success');
    },
    [target],
  );
}

async function printCollection(ids: string[]): Promise<void> {
  if (!ids.length || busy.value) {
    return;
  }
  const printOptions: PrintOptions = {
    ...options.value,
    paper: 'A4',
    page_range: null,
  };
  await requestPrint(
    ids,
    async () => {
      const error = await store.printFiles(ids, printOptions);
      if (!error) {
        closeCollection();
      }
      showToast(error ?? '已开始打印', error ? 'error' : 'success');
    },
    collectionImages.value,
  );
}
</script>

<template>
  <div class="home">
    <section class="hero">
      <div class="hero-copy">
        <h1>你好！<br />需要打印什么呢？</h1>
        <p class="sub">支持文档、图片、表格等多种文件格式</p>
      </div>

      <div class="hero-art" aria-hidden="true">
        <img :src="mascotArt" class="hero-mascot" alt="" />
      </div>
    </section>

    <section class="upper-grid">
      <div class="panel file-panel">
        <header class="panel-head">
          <div class="title-wrap">
            <span class="step">1</span>
            <h2>选择文件</h2>
            <LoadingSpinner v-if="showFilesRefresh && store.files.length" :size="14" label="正在刷新文件" />
          </div>
          <label class="search">
            <AppIcon name="search" :size="16" />
            <input v-model="search" type="search" placeholder="搜索文件…" />
          </label>
        </header>

        <div class="tabs-row">
          <div class="tabs">
            <button v-for="item in tabs" :key="item.key" type="button" class="tab" :class="{ active: tab === item.key }"
              @click="tab = item.key">
              <AppIcon :name="item.icon" :size="15" />
              {{ item.label }}
            </button>
          </div>

          <button v-if="store.hiddenImageCount || store.showAllImages" type="button" class="source-link"
            :aria-label="store.showAllImages ? '点击只看需要打印的图片' : '点击查看全部图片'"
            :aria-describedby="sourceTip ? 'source-hint' : undefined" @mouseenter="showSourceTip"
            @mouseleave="hideSourceTip" @focus="showSourceTip" @blur="hideSourceTip"
            @click="store.setShowAllImages(!store.showAllImages)">
            {{ store.showAllImages ? '只看需要打印的' : '查看全部图片' }}
          </button>
        </div>

        <div v-if="store.filesLoading && !store.files.length" class="empty-state">
          <LoadingSpinner :size="30" label="正在读取文件" />
          <p>正在读取文件…</p>
        </div>
        <div v-else-if="gridEntries.length" class="file-grid">
          <template v-for="(entry, index) in gridEntries" :key="entry.key">
            <ImageCollectionCard v-if="entry.type === 'collection'" :images="entry.images"
              :latest="index === 0" @open="openCollection(entry.images)" />
            <FileCard v-else :file="entry.file" :selected="entry.file.id === selected?.id" :latest="index === 0"
              @select="store.selectFile" />
          </template>
        </div>
        <div v-else class="empty-state">
          <AppIcon name="file" :size="40" />
          <p>{{ search ? '没有找到匹配的文件' : '还没有收到文件，把作业发到微信或放进打印收件箱吧' }}</p>
        </div>

        <input ref="localFileInput" class="hidden-file" type="file" :accept="LOCAL_FILE_ACCEPT"
          @change="onLocalFilePicked" />
        <button type="button" class="browse-note" :disabled="uploading" @click="browseLocalFile">
          <LoadingSpinner v-if="uploading" :size="13" label="正在读取文件" />
          <AppIcon v-else name="folder" :size="15" />
          {{ uploading ? '正在读取文件…' : '找不到想要的文件？点击浏览更多文件…' }}
        </button>
      </div>

      <FilePreview :file="selected" @adjust="openSelectedReview" @changed="onReviewChanged" />
    </section>

    <section class="lower-grid">
      <PrintOptionsPanel v-model="options" :file="selected" />

      <aside class="action-card" :class="{ ready }">
        <div class="action-head">
          <span class="action-icon">
            <AppIcon :name="ready ? 'check' : 'printer'" :size="28" />
          </span>
          <div class="action-copy">
            <h2>{{ ready ? '准备就绪！' : '准备打印' }}</h2>
            <p
              v-if="selectedImageInfo"
              class="action-summary"
              :title="`${selectedImageInfo.summary}${selectedImageInfo.mode === 'auto' ? ' · A4 黑白' : ''}`"
            >
              <span class="action-summary-text">{{ selectedImageInfo.summary }}</span>
              <span v-if="selectedImageInfo.mode === 'auto'" class="action-summary-suffix">
                · A4 黑白
              </span>
            </p>
            <p v-else>{{ ready ? '点击后直接发送到打印机' : '选好文件和参数后，点这里开始打印' }}</p>
          </div>
        </div>

        <button type="button" class="print-button" :disabled="busy || !selected" @click="primaryAction">
          <LoadingSpinner v-if="busy" :size="18" label="正在提交打印" />
          <AppIcon v-else name="printer" :size="22" />
          {{ busy ? '处理中…' : '开始打印' }}
        </button>
      </aside>
    </section>

    <ImageCollectionModal :open="collectionOpen" :images="collectionImages" :busy="busy"
      @close="closeCollection" @print="printCollection" @review="reviewCollection" />

    <LocalFilePrintModal :open="localOpen" :file="localFile" :busy="busy" @close="closeLocalFile"
      @print="printLocalFile" />

    <ImageReviewModal :open="reviewOpen" :files="reviewFiles" :busy="busy" :lock-body="!collectionOpen"
      @close="closeReview" @changed="onReviewChanged" />

    <Teleport to="body">
      <Transition name="warning-fade">
        <div v-if="warning" class="warning-overlay" @click.self="closeWarning">
          <section class="warning-modal" role="dialog" aria-modal="true" aria-label="打印前确认">
            <h2>打印前看一眼</h2>
            <p class="warning-sub">
              有 {{ warning.messages.length }} 处可能影响打印效果：
            </p>
            <ul class="warning-list">
              <li v-for="(message, index) in warning.messages" :key="index">
                {{ message }}
              </li>
            </ul>
            <footer class="warning-actions">
              <button type="button" class="warning-ghost" @click="closeWarning">
                取消
              </button>
              <button type="button" class="warning-ghost" @click="reviewWarning">
                先看看
              </button>
              <button type="button" class="warning-print" @click="confirmWarning">
                仍然打印
              </button>
            </footer>
          </section>
        </div>
      </Transition>
    </Teleport>

    <Transition name="toast">
      <div v-if="toast" class="toast" :class="toast.tone" role="status" aria-live="polite">
        {{ toast.text }}
      </div>
    </Transition>

    <Teleport to="body">
      <div v-if="sourceTip" id="source-hint" class="source-tooltip" role="tooltip"
        :style="{ right: `${sourceTip.right}px`, top: `${sourceTip.top}px` }">
        {{ sourceHint }}
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.home {
  display: flex;
  flex-direction: column;
  gap: 12px;
  height: 100%;
  min-height: 0;
  max-width: 1380px;
  margin: 0 auto;
  padding: 16px 24px;
  overflow: hidden;
}

.hero {
  position: relative;
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: minmax(0, 1.1fr) clamp(160px, 20vw, 320px);
  align-items: center;
  gap: clamp(4px, 1.1vh, 12px);
  min-height: clamp(140px, 30vh, 340px);
  padding: clamp(10px, 2vh, 22px) clamp(16px, 2vw, 30px);
  border-radius: 14px;
  overflow: hidden;
  background: #e6f1ff;
}

.hero::after {
  content: '';
  position: absolute;
  right: -80px;
  bottom: -120px;
  width: 320px;
  height: 320px;
  border-radius: 50%;
  background: rgba(85, 155, 255, 0.12);
}

.hero-copy {
  position: relative;
  z-index: 2;
}

.hero h1 {
  margin: 0;
  font-size: clamp(22px, calc(3vh + 10px), 42px);
  line-height: 1.2;
  color: #143253;
  letter-spacing: 0.02em;
}

.sub {
  margin: clamp(4px, 1vh, 9px) 0 0;
  max-width: 520px;
  color: #5f7c9b;
  font-size: clamp(11.5px, 2vh, 15px);
  line-height: 1.6;
}

.hero-art {
  position: relative;
  align-self: center;
  height: clamp(80px, 22vh, 260px);
  display: grid;
  place-items: center;
  z-index: 1;
}

.hero-mascot {
  width: 100%;
  height: 100%;
  object-fit: contain;
  mix-blend-mode: multiply;
  -webkit-mask-image: radial-gradient(ellipse at 50% 52%, #000 62%, transparent 84%);
  mask-image: radial-gradient(ellipse at 50% 52%, #000 62%, transparent 84%);
}

.upper-grid {
  flex: 1 1 auto;
  min-height: 0;
  display: grid;
  grid-template-columns: minmax(0, 1.72fr) minmax(300px, 0.78fr);
  gap: 16px;
  align-items: stretch;
}

.lower-grid {
  flex: 0 0 auto;
  display: grid;
  grid-template-columns: minmax(0, 1.72fr) minmax(300px, 0.78fr);
  gap: 16px;
  align-items: start;
}

.panel {
  background: rgba(255, 255, 255, 0.9);
  border: 1px solid rgba(90, 150, 225, 0.14);
  border-radius: 12px;
  padding: 22px;
}

.file-panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
  min-height: 0;
  padding: 14px 16px;
}

.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 8px;
}

.title-wrap {
  display: flex;
  align-items: center;
  gap: 10px;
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

.panel-head h2 {
  margin: 0;
  font-size: 18px;
  color: #17324d;
}

.search {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 238px;
  height: 38px;
  border: 1.5px solid #e2edf9;
  border-radius: 8px;
  background: #fbfdff;
  padding: 0 12px;
  color: #8aa2ba;
}

.search:focus-within {
  border-color: #9fc8fb;
}

.search input {
  flex: 1;
  min-width: 0;
  height: 100%;
  border: none;
  background: transparent;
  padding: 0;
  font-size: 13px;
  color: #1d3853;
  outline: none;
}

.tabs-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  margin-bottom: 8px;
  min-width: 0;
}

.tabs {
  display: flex;
  flex: none;
  max-width: 100%;
  gap: 8px;
  overflow-x: auto;
}

.tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  border: none;
  background: #f5f9ff;
  color: #6f89a3;
  border-radius: 7px;
  padding: 8px 18px;
  font-size: 13px;
  cursor: pointer;
  white-space: nowrap;
}

.tab.active {
  background: #2f7cf6;
  color: #fff;
}

.source-link {
  position: relative;
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  padding: 6px 12px;
  border: 1px solid transparent;
  border-radius: 999px;
  background: transparent;
  color: #2f7cf6;
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
}

.source-link:hover {
  background: #eef6ff;
  border-color: #dbeafa;
}

.source-tooltip {
  /* Teleport 到 body 后使用 fixed 定位，避免被文件卡片等层叠上下文遮挡。 */
  position: fixed;
  z-index: 1000;
  width: max-content;
  max-width: 300px;
  padding: 7px 10px;
  border-radius: 8px;
  background: rgba(20, 50, 83, 0.94);
  color: #fff;
  font-size: 11.5px;
  font-weight: 400;
  line-height: 1.6;
  text-align: left;
  white-space: normal;
  pointer-events: none;
}

.source-tooltip::before {
  content: '';
  position: absolute;
  bottom: 100%;
  right: 16px;
  border: 5px solid transparent;
  border-top-width: 0;
  border-bottom-color: rgba(20, 50, 83, 0.94);
}

.file-grid {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  grid-auto-rows: minmax(150px, 1fr);
  align-content: stretch;
  gap: 12px;
  padding-right: 4px;
}

.empty-state {
  flex: 1;
  min-height: 190px;
  display: grid;
  place-items: center;
  align-content: center;
  gap: 10px;
  border: 1.5px dashed #dbe9f8;
  border-radius: 10px;
  color: #93aac1;
  text-align: center;
  padding: 18px;
}

.empty-state p {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
}

.browse-note {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 7px 0 0;
  padding: 0;
  border: none;
  background: transparent;
  color: #7f97b0;
  font-size: 12px;
  cursor: pointer;
}

.browse-note:hover {
  color: #2f7cf6;
}

.browse-note:disabled {
  cursor: progress;
  opacity: 0.7;
}

.hidden-file {
  display: none;
}

.action-card {
  display: flex;
  flex-direction: column;
  justify-content: center;
  gap: 8px;
  padding: 14px 18px;
  border-radius: 12px;
  background: #eef5ff;
  border: 1px solid rgba(80, 145, 225, 0.16);
}

.action-card.ready {
  background: #e8f8ef;
  border-color: rgba(46, 180, 110, 0.22);
}

.action-head {
  display: flex;
  align-items: center;
  gap: 13px;
}

.action-icon {
  width: 48px;
  height: 48px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  color: #fff;
  background: #3b86f7;
}

.action-card.ready .action-icon {
  background: #22a866;
}

.action-copy {
  flex: 1;
  min-width: 0;
}

.action-head h2 {
  margin: 0;
  font-size: 20px;
  color: #143253;
}

.action-head p {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: #6f8aa6;
  /* 这里只保留一行摘要，完整内容放在 title 里悬停查看。 */
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.action-summary {
  display: flex;
  align-items: baseline;
  min-width: 0;
}

.action-summary-text {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.action-summary-suffix {
  flex: none;
}

.warning-overlay {
  position: fixed;
  inset: 0;
  z-index: 100;
  display: grid;
  place-items: center;
  padding: 20px;
  background: rgba(16, 42, 72, 0.46);
  backdrop-filter: blur(2px);
}

.warning-modal {
  width: min(520px, 92vw);
  padding: 20px 22px;
  border-radius: 16px;
  background: #fbfdff;
  box-shadow: 0 24px 70px rgba(12, 45, 90, 0.3);
}

.warning-modal h2 {
  margin: 0;
  font-size: 20px;
  color: #143253;
}

.warning-sub {
  margin: 6px 0 10px;
  font-size: 12.5px;
  color: #7089a3;
}

.warning-list {
  margin: 0;
  padding-left: 18px;
  max-height: 220px;
  overflow-y: auto;
  color: #5f4a26;
  font-size: 13px;
  line-height: 1.7;
}

.warning-actions {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  margin-top: 16px;
}

.warning-ghost {
  height: 38px;
  padding: 0 16px;
  border: 1px solid #dce8f6;
  border-radius: 8px;
  background: #fff;
  color: #5f7f9f;
  font-size: 13px;
  cursor: pointer;
}

.warning-print {
  height: 38px;
  padding: 0 20px;
  border: none;
  border-radius: 8px;
  background: #e8a33a;
  color: #fff;
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
}

.warning-fade-enter-active,
.warning-fade-leave-active {
  transition: opacity 0.16s ease;
}

.warning-fade-enter-from,
.warning-fade-leave-to {
  opacity: 0;
}

.toast {
  position: fixed;
  top: 26px;
  left: 50%;
  transform: translate(-50%, 0);
  z-index: 50;
  max-width: min(72vw, 560px);
  padding: 11px 24px;
  border-radius: 999px;
  color: #fff;
  font-size: 14px;
  font-weight: 600;
  text-align: center;
  pointer-events: none;
  box-shadow: 0 10px 30px rgba(20, 70, 140, 0.22);
}

.toast.success {
  background: #1f9d63;
}

.toast.error {
  background: #d64545;
}

.toast-enter-active,
.toast-leave-active {
  transition: opacity 0.2s ease, transform 0.2s ease;
}

.toast-enter-from,
.toast-leave-to {
  opacity: 0;
  transform: translate(-50%, -8px);
}

.print-button {
  height: 50px;
  border: none;
  border-radius: 10px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: #fff;
  font-size: 17px;
  font-weight: 700;
  letter-spacing: 0.04em;
  cursor: pointer;
  background: #2f7cf6;
}

.action-card.ready .print-button {
  background: #22b573;
}

.print-button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.assistant-line {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.7;
  color: #6f8aa6;
  white-space: pre-wrap;
  max-height: 120px;
  overflow: auto;
}

@media (max-height: 820px) {
  .file-grid {
    grid-auto-rows: minmax(110px, 1fr);
  }

  .home :deep(.file-card) {
    gap: 1px;
    padding: 6px;
  }

  .home :deep(.thumb) {
    min-height: 40px;
  }

  .home :deep(.kind-icon) {
    width: 38px;
    height: 46px;
  }

  .home :deep(.name) {
    margin-top: 2px;
    font-size: 12px;
  }

  .home :deep(.meta) {
    font-size: 10px;
  }

  .home :deep(.file-card .meta:last-child) {
    display: none;
  }

  .panel-head {
    margin-bottom: 6px;
  }

  .tabs-row {
    margin-bottom: 6px;
  }

  .browse-note {
    margin-top: 4px;
  }

  .home :deep(.field select),
  .home :deep(.stepper),
  .home :deep(.segmented),
  .home :deep(.page-picker-button) {
    height: 34px;
  }

  .action-card {
    gap: 6px;
    padding: 10px 14px;
  }

  .action-icon {
    width: 40px;
    height: 40px;
  }

  .print-button {
    height: 44px;
  }
}

@media (max-height: 780px),
(min-aspect-ratio: 19/10) {
  .hero {
    min-height: 100px;
    padding: 10px 22px;
  }

  .hero h1 {
    font-size: 24px;
  }

  .hero-art {
    align-self: center;
    height: 95px;
  }

  .sub {
    font-size: 12px;
  }
}

@media (max-height: 780px) {
  .home {
    gap: 10px;
    padding: 12px 20px;
  }
}

@media (max-width: 1200px) {
  .hero {
    grid-template-columns: minmax(0, 1fr) 220px;
  }

  .file-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 980px) {
  .home {
    height: auto;
    min-height: 0;
    padding: 16px;
    overflow: visible;
  }

  .upper-grid,
  .lower-grid {
    grid-template-columns: 1fr;
    flex: 0 0 auto;
  }

  .file-grid {
    grid-auto-rows: auto;
  }

  .hero {
    grid-template-columns: 1fr;
    padding: clamp(14px, 2vh, 24px);
  }

  .hero-art {
    height: clamp(100px, 16vh, 160px);
    align-self: center;
  }

  .file-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .panel-head {
    flex-direction: column;
    align-items: stretch;
  }

  .search {
    width: 100%;
  }
}

@media (max-width: 560px) {
  .file-grid {
    grid-template-columns: 1fr;
    overflow: visible;
  }

  .hero h1 {
    font-size: 30px;
  }
}

/* 极矮屏兜底：允许内容区滚动，避免模块互相重叠。 */
@media (max-height: 560px) {
  .home {
    overflow-y: auto;
  }

  .upper-grid {
    flex: 0 0 auto;
    min-height: 260px;
  }
}
</style>
