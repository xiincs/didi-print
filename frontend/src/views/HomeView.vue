<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import AppIcon from '../components/AppIcon.vue';
import CommandBar from '../components/CommandBar.vue';
import FileCard from '../components/FileCard.vue';
import FilePreview from '../components/FilePreview.vue';
import PrintOptionsPanel from '../components/PrintOptionsPanel.vue';
import { useAppStore } from '../stores/app';
import type { FileItem, PrintOptions } from '../types';

const store = useAppStore();
const tab = ref<'recent' | 'doc' | 'image' | 'other'>('recent');
const search = ref('');
const options = ref<PrintOptions>({
  paper: 'A4',
  color: 'mono',
  duplex: 'simplex',
  copies: 1,
  fit: 'fit',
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
  { key: 'recent', label: '最近使用' },
  { key: 'doc', label: '文档' },
  { key: 'image', label: '图片' },
  { key: 'other', label: '其他' },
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
    reply.copies !== options.value.copies
  );
});

const optionsSummary = computed(() => {
  const value = replyOptions.value;
  const color = value.color === 'color' ? '彩色' : '黑白';
  const duplex = value.duplex === 'duplex' ? '双面' : '单面';
  return `${value.paper} · ${color} · ${duplex} · ${value.copies} 份`;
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
  return `打印${options.value.copies}份，${color}，${duplex}，${options.value.paper}`;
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
        <p class="eyebrow">家庭打印助手</p>
        <h1>你好！<br />需要打印什么呢？</h1>
        <p class="sub">支持文档、图片、表格等多种文件格式；微信收到的新作业会自动出现在这里。</p>
      </div>

      <div class="hero-art" aria-hidden="true">
        <span class="hero-sheet sheet-a"></span>
        <span class="hero-sheet sheet-b"></span>
        <span class="hero-printer"><AppIcon name="printer" :size="86" /></span>
        <span class="hero-spark spark-a"><AppIcon name="spark" :size="18" /></span>
        <span class="hero-spark spark-b"><AppIcon name="spark" :size="14" /></span>
      </div>

      <div class="hero-steps">
        <p class="steps-title">简单三步：</p>
        <ol>
          <li><span>1</span>选择文件</li>
          <li><span>2</span>确认设置</li>
          <li><span>3</span>开始打印</li>
        </ol>
      </div>
    </section>

    <section class="upper-grid">
      <div class="panel file-panel">
        <header class="panel-head">
          <div class="title-wrap">
            <span class="step">1</span>
            <h2>选择文件</h2>
          </div>
          <label class="search">
            <input v-model="search" type="search" placeholder="搜索文件…" />
          </label>
        </header>

        <div class="tabs">
          <button
            v-for="item in tabs"
            :key="item.key"
            type="button"
            class="tab"
            :class="{ active: tab === item.key }"
            @click="tab = item.key"
          >
            {{ item.label }}
          </button>
        </div>

        <div v-if="filteredFiles.length" class="file-grid">
          <FileCard
            v-for="file in filteredFiles"
            :key="file.id"
            :file="file"
            :selected="file.id === selected?.id"
            @select="store.selectFile"
          />
        </div>
        <div v-else class="empty-state">
          <AppIcon name="file" :size="40" />
          <p>{{ search ? '没有找到匹配的文件' : '还没有收到文件，把作业发到微信或放进打印收件箱吧' }}</p>
        </div>

        <p class="browse-note">
          <AppIcon name="file" :size="15" />
          自动监听微信接收目录；也可以手动放入“打印收件箱”。
        </p>
      </div>

      <FilePreview :file="selected" />
    </section>

    <section class="lower-grid">
      <div class="panel">
        <PrintOptionsPanel v-model="options" :capabilities="store.printer?.capabilities" />
      </div>

      <aside class="action-card" :class="{ ready: showConfirm }">
        <div class="action-head">
          <span class="action-icon"><AppIcon :name="showConfirm ? 'check' : 'printer'" :size="28" /></span>
          <div>
            <h2>{{ showConfirm ? '准备就绪！' : '准备打印' }}</h2>
            <p>{{ showConfirm ? '确认后将发送打印任务' : '选好文件后，点这里或直接说“打印”' }}</p>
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

        <button
          type="button"
          class="print-button"
          :disabled="busy || (!showConfirm && !store.pendingFiles.length)"
          @click="primaryAction"
        >
          <AppIcon name="printer" :size="22" />
          {{ showConfirm ? '确认打印' : '开始打印' }}
        </button>

        <button v-if="showConfirm" type="button" class="cancel-button" @click="store.cancelPrint()">
          取消
        </button>

        <p v-if="store.lastReply && !showConfirm" class="assistant-line">
          {{ store.lastReply.message }}
        </p>
        <p v-else-if="!showConfirm" class="action-tip">
          默认 A4、黑白、单面、1 份；想改份数或纸张，直接在下方输入。
        </p>
      </aside>
    </section>

    <CommandBar />
  </div>
</template>

<style scoped>
.home {
  display: flex;
  flex-direction: column;
  gap: 20px;
  max-width: 1380px;
  margin: 0 auto;
  padding: 24px 28px 28px;
}

.hero {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) 260px minmax(210px, 0.6fr);
  align-items: center;
  gap: 12px;
  min-height: 218px;
  padding: 30px 34px;
  border-radius: 28px;
  overflow: hidden;
  background:
    radial-gradient(circle at 76% 30%, rgba(255, 255, 255, 0.55), transparent 55%),
    linear-gradient(120deg, #e6f1ff 0%, #d9eaff 55%, #eaf4ff 100%);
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

.eyebrow {
  margin: 0 0 10px;
  font-size: 12px;
  letter-spacing: 0.24em;
  color: #4a80c0;
  font-weight: 600;
}

.hero h1 {
  margin: 0;
  font-size: clamp(30px, 3.4vw, 46px);
  line-height: 1.16;
  color: #143253;
  letter-spacing: 0.02em;
}

.sub {
  margin: 14px 0 0;
  max-width: 520px;
  color: #5f7c9b;
  font-size: 14px;
  line-height: 1.7;
}

.hero-art {
  position: relative;
  height: 170px;
  display: grid;
  place-items: center;
  z-index: 1;
}

.hero-printer {
  width: 140px;
  height: 140px;
  border-radius: 38px;
  display: grid;
  place-items: center;
  color: #fff;
  background: linear-gradient(150deg, #6dafff, #2f7cf6 70%);
  box-shadow: 0 24px 44px rgba(39, 107, 214, 0.3);
  transform: rotate(-3deg);
}

.hero-sheet {
  position: absolute;
  width: 72px;
  height: 54px;
  border-radius: 10px;
  background: #fff;
  box-shadow: 0 10px 22px rgba(33, 84, 158, 0.16);
}

.sheet-a {
  top: 6px;
  right: 22px;
  transform: rotate(9deg);
}

.sheet-b {
  bottom: 8px;
  left: 12px;
  transform: rotate(-12deg);
}

.hero-spark {
  position: absolute;
  color: #ffb020;
}

.spark-a {
  top: 16px;
  left: 24px;
}

.spark-b {
  bottom: 28px;
  right: 4px;
}

.hero-steps {
  position: relative;
  z-index: 2;
  background: rgba(255, 255, 255, 0.78);
  border-radius: 18px;
  padding: 18px 20px;
  box-shadow: 0 14px 30px rgba(38, 95, 175, 0.1);
}

.steps-title {
  margin: 0 0 10px;
  font-size: 13px;
  font-weight: 700;
  color: #2a4e75;
}

.hero-steps ol {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 9px;
  font-size: 13px;
  color: #3f5f80;
}

.hero-steps li {
  display: flex;
  align-items: center;
  gap: 9px;
}

.hero-steps li span {
  width: 21px;
  height: 21px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  font-size: 11px;
  font-weight: 700;
  color: #fff;
  background: #2f7cf6;
}

.upper-grid,
.lower-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.72fr) minmax(300px, 0.78fr);
  gap: 20px;
  align-items: stretch;
}

.panel {
  background: rgba(255, 255, 255, 0.9);
  border: 1px solid rgba(90, 150, 225, 0.14);
  border-radius: 22px;
  padding: 22px;
  box-shadow: 0 12px 30px rgba(32, 90, 170, 0.08);
}

.file-panel {
  display: flex;
  flex-direction: column;
  min-width: 0;
}

.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 14px;
}

.title-wrap {
  display: flex;
  align-items: center;
  gap: 10px;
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

.panel-head h2 {
  margin: 0;
  font-size: 18px;
  color: #17324d;
}

.search input {
  width: 210px;
  height: 38px;
  border: 1.5px solid #e2edf9;
  border-radius: 11px;
  background: #fbfdff;
  padding: 0 13px;
  font-size: 13px;
  outline: none;
}

.search input:focus {
  border-color: #9fc8fb;
}

.tabs {
  display: flex;
  gap: 6px;
  margin-bottom: 14px;
  overflow-x: auto;
}

.tab {
  border: none;
  background: transparent;
  color: #6f89a3;
  border-radius: 10px;
  padding: 8px 13px;
  font-size: 13px;
  cursor: pointer;
  white-space: nowrap;
}

.tab.active {
  background: #2f7cf6;
  color: #fff;
  box-shadow: 0 8px 18px rgba(47, 124, 246, 0.22);
}

.file-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.empty-state {
  flex: 1;
  min-height: 190px;
  display: grid;
  place-items: center;
  align-content: center;
  gap: 10px;
  border: 1.5px dashed #dbe9f8;
  border-radius: 16px;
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
  margin: 14px 0 0;
  color: #8aa2ba;
  font-size: 12px;
}

.action-card {
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 22px;
  border-radius: 22px;
  background: linear-gradient(155deg, #eef5ff, #dcecff);
  border: 1px solid rgba(80, 145, 225, 0.16);
  box-shadow: 0 12px 30px rgba(32, 90, 170, 0.08);
}

.action-card.ready {
  background: linear-gradient(155deg, #eafaf1, #d9f5e6);
  border-color: rgba(46, 180, 110, 0.22);
}

.action-head {
  display: flex;
  align-items: center;
  gap: 13px;
}

.action-icon {
  width: 52px;
  height: 52px;
  border-radius: 16px;
  display: grid;
  place-items: center;
  color: #fff;
  background: linear-gradient(145deg, #5ea4ff, #2374ef);
  box-shadow: 0 10px 20px rgba(35, 116, 239, 0.24);
}

.action-card.ready .action-icon {
  background: linear-gradient(145deg, #4bcf8b, #1fa864);
  box-shadow: 0 10px 20px rgba(31, 168, 100, 0.24);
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
  border-radius: 14px;
  background: rgba(255, 255, 255, 0.72);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.confirm-list > div {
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
  height: 58px;
  border: none;
  border-radius: 16px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  color: #fff;
  font-size: 17px;
  font-weight: 700;
  letter-spacing: 0.04em;
  cursor: pointer;
  background: linear-gradient(135deg, #3182f6, #1f6fed);
  box-shadow: 0 14px 26px rgba(31, 111, 237, 0.28);
}

.action-card.ready .print-button {
  background: linear-gradient(135deg, #34c37b, #15a05c);
  box-shadow: 0 14px 26px rgba(21, 160, 92, 0.24);
}

.print-button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
  box-shadow: none;
}

.cancel-button {
  border: none;
  background: transparent;
  color: #7089a3;
  font-size: 13px;
  cursor: pointer;
  padding: 2px;
}

.assistant-line,
.action-tip {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.7;
  color: #6f8aa6;
  white-space: pre-wrap;
  max-height: 120px;
  overflow: auto;
}

@media (max-width: 1200px) {
  .hero {
    grid-template-columns: minmax(0, 1fr) 220px;
  }

  .hero-steps {
    display: none;
  }

  .file-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 980px) {
  .upper-grid,
  .lower-grid {
    grid-template-columns: 1fr;
  }

  .home {
    padding: 16px;
  }

  .hero {
    grid-template-columns: 1fr;
    padding: 24px;
  }

  .hero-art {
    display: none;
  }

  .file-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .panel-head {
    flex-direction: column;
    align-items: stretch;
  }

  .search input {
    width: 100%;
  }
}

@media (max-width: 560px) {
  .file-grid {
    grid-template-columns: 1fr;
  }

  .hero h1 {
    font-size: 30px;
  }
}
</style>
