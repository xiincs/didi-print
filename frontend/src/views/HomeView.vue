<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import AppIcon from '../components/AppIcon.vue';
import FileCard from '../components/FileCard.vue';
import FilePreview from '../components/FilePreview.vue';
import LoadingSpinner from '../components/LoadingSpinner.vue';
import PrintOptionsPanel from '../components/PrintOptionsPanel.vue';
import { useAppStore } from '../stores/app';
import type { FileItem, PrintOptions } from '../types';
import mascotArt from '../assets/proto/mascot.png';

const store = useAppStore();
const tab = ref<'recent' | 'doc' | 'image' | 'other'>('recent');
const search = ref('');
const options = ref<PrintOptions>({
  paper: 'A4',
  color: 'mono',
  duplex: 'simplex',
  copies: 1,
  fit: 'fit',
  orientation: 'portrait',
});

onMounted(() => {
  void store.initialize();
});

watch(
  () => store.lastReply?.options,
  (replyOptions) => {
    if (replyOptions) {
      options.value = { ...replyOptions };
    }
  },
);

const tabs = [
  { key: 'recent', label: '最近使用', icon: 'clock' },
  { key: 'doc', label: '文档', icon: 'file' },
  { key: 'image', label: '图片', icon: 'image' },
  { key: 'other', label: '其他', icon: 'folder' },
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
    if (tab.value === 'other' && !['pdf', 'word', 'image'].includes(file.kind)) {
      return false;
    }
    return !keyword || file.name.toLowerCase().includes(keyword);
  });
});

const selected = computed(() => store.selectedFile);
const showConfirm = computed(
  () => store.lastReply?.action === 'show_confirm' && store.lastReply.requires_confirmation,
);
const ready = computed(() => showConfirm.value || store.pendingFiles.length > 0);
const busy = computed(() => store.loading);

const replyOptions = computed(() => store.lastReply?.options ?? options.value);

const optionsDiffer = computed(() => {
  const reply = store.lastReply?.options;
  if (!reply) {
    return false;
  }
  return (
    reply.paper !== options.value.paper ||
    reply.color !== options.value.color ||
    reply.duplex !== options.value.duplex ||
    reply.copies !== options.value.copies ||
    reply.orientation !== options.value.orientation
  );
});

const optionsSummary = computed(() => {
  const value = replyOptions.value;
  const color = value.color === 'color' ? '彩色' : '黑白';
  const duplex = value.duplex === 'duplex' ? '双面' : '单面';
  const orientation = value.orientation === 'landscape' ? '横向' : '纵向';
  return `${value.paper} · ${orientation} · ${color} · ${duplex} · ${value.copies} 份`;
});

const confirmFiles = computed(() => {
  const ids = store.lastReply?.file_ids ?? [];
  if (!ids.length) {
    return store.selectedFile ? [store.selectedFile] : [];
  }
  return store.files.filter((file) => ids.includes(file.id));
});

const confirmFilesText = computed(() => {
  const files = confirmFiles.value;
  if (!files.length) {
    return '还没有选择文件';
  }
  if (files.length === 1) {
    return files[0].name;
  }
  return `${files[0].name} 等 ${files.length} 个文件`;
});

function buildPrintMessage(): string {
  const color = options.value.color === 'color' ? '彩色' : '黑白';
  const duplex = options.value.duplex === 'duplex' ? '双面' : '单面';
  const orientation = options.value.orientation === 'landscape' ? '横向' : '纵向';
  return `打印${options.value.copies}份，${orientation}，${color}，${duplex}，${options.value.paper}`;
}

async function primaryAction(): Promise<void> {
  if (showConfirm.value && !optionsDiffer.value) {
    await store.confirmPrint();
    return;
  }
  if (showConfirm.value && optionsDiffer.value) {
    await store.sendMessage(buildPrintMessage());
    return;
  }
  await store.sendMessage(buildPrintMessage());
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
            <LoadingSpinner v-if="store.filesLoading && store.files.length" :size="14" label="正在刷新文件" />
          </div>
          <label class="search">
            <AppIcon name="search" :size="16" />
            <input v-model="search" type="search" placeholder="搜索文件…" />
          </label>
        </header>

        <div class="tabs">
          <button v-for="item in tabs" :key="item.key" type="button" class="tab" :class="{ active: tab === item.key }"
            @click="tab = item.key">
            <AppIcon :name="item.icon" :size="15" />
            {{ item.label }}
          </button>
        </div>

        <div v-if="store.filesLoading && !store.files.length" class="empty-state">
          <LoadingSpinner :size="30" label="正在读取文件" />
          <p>正在读取文件…</p>
        </div>
        <div v-else-if="filteredFiles.length" class="file-grid">
          <FileCard v-for="file in filteredFiles" :key="file.id" :file="file" :selected="file.id === selected?.id"
            @select="store.selectFile" />
        </div>
        <div v-else class="empty-state">
          <AppIcon name="file" :size="40" />
          <p>{{ search ? '没有找到匹配的文件' : '还没有收到文件，把作业发到微信或放进打印收件箱吧' }}</p>
        </div>

        <button type="button" class="browse-note" @click="store.loadFiles()">
          <AppIcon name="folder" :size="15" />
          找不到想要的文件？点击浏览更多文件…
        </button>
      </div>

      <FilePreview :file="selected" />
    </section>

    <section class="lower-grid">
      <PrintOptionsPanel v-model="options" />

      <aside class="action-card" :class="{ ready }">
        <div class="action-head">
          <span class="action-icon">
            <AppIcon :name="ready ? 'check' : 'printer'" :size="28" />
          </span>
          <div>
            <h2>{{ ready ? '准备就绪！' : '准备打印' }}</h2>
            <p>{{ ready ? '确认后将发送打印任务' : '选好文件和参数后，点这里开始打印' }}</p>
          </div>
        </div>

        <dl v-if="showConfirm" class="confirm-list">
          <div>
            <dt>文件</dt>
            <dd :title="confirmFilesText">{{ confirmFilesText }}</dd>
          </div>
          <div>
            <dt>设置</dt>
            <dd>{{ optionsSummary }}</dd>
          </div>
        </dl>

        <button type="button" class="print-button" :disabled="busy || (!showConfirm && !store.pendingFiles.length)"
          @click="primaryAction">
          <LoadingSpinner v-if="busy" :size="18" label="正在提交打印" />
          <AppIcon v-else name="printer" :size="22" />
          {{ busy ? '处理中…' : '开始打印' }}
        </button>

        <button v-if="showConfirm" type="button" class="cancel-button" @click="store.cancelPrint()">
          取消
        </button>
      </aside>
    </section>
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

.tabs {
  display: flex;
  gap: 8px;
  margin-bottom: 8px;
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

.action-head h2 {
  margin: 0;
  font-size: 20px;
  color: #143253;
}

.action-head p {
  margin: 4px 0 0;
  font-size: 12.5px;
  color: #6f8aa6;
}

.confirm-list {
  margin: 0;
  padding: 12px 14px;
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.72);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.confirm-list>div {
  display: flex;
  gap: 12px;
  align-items: baseline;
}

.confirm-list dt {
  flex: 0 0 32px;
  font-size: 12px;
  color: #8298af;
}

.confirm-list dd {
  margin: 0;
  font-size: 13px;
  color: #244663;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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

.cancel-button {
  border: none;
  background: transparent;
  color: #7089a3;
  font-size: 13px;
  cursor: pointer;
  padding: 2px;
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

  .tabs {
    margin-bottom: 6px;
  }

  .browse-note {
    margin-top: 4px;
  }

  .home :deep(.field select),
  .home :deep(.stepper),
  .home :deep(.segmented) {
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
    min-height: 140px;
    padding: 10px 22px;
  }

  .hero h1 {
    font-size: 24px;
  }

  .hero-art {
    align-self: center;
    height: 100px;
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
