<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import type { FileItem, ImageReport } from '../types';
import { api } from '../api/client';
import ImageCornersModal from './ImageCornersModal.vue';
import ImageZoomModal from './ImageZoomModal.vue';
import LoadingSpinner from './LoadingSpinner.vue';

const props = defineProps<{
  open: boolean;
  files: FileItem[];
  busy?: boolean;
  // 从图片集上方打开时，由图片集继续锁定页面滚动，关闭检查单后回到图片集。
  lockBody?: boolean;
}>();

const emit = defineEmits<{ close: []; changed: [] }>();

const reports = ref<Record<string, ImageReport>>({});
const failedPreviews = ref<Record<string, boolean>>({});
const loading = ref(false);
const saving = ref<string | null>(null);
const rerunning = ref<string | null>(null);
const error = ref('');
const changed = ref(false);
const cornerFile = ref<FileItem | null>(null);
const zoomFile = ref<FileItem | null>(null);
const zoomPage = ref(1);
let requestSeq = 0;

const images = computed(() => props.files.filter((file) => file.kind === 'image'));
const attentionCount = computed(
  () =>
    images.value.filter((file) => reports.value[file.id]?.needs_attention).length,
);
const analyzedCount = computed(
  () => images.value.filter((file) => reports.value[file.id]?.analyzed).length,
);
// Agent 拆页后按页预览：拆成几页就展示几页，否则只展示第 1 页。
const previewPagesByFile = computed(() => {
  const pages: Record<string, number[]> = {};
  for (const file of images.value) {
    const report = reports.value[file.id];
    const count = report?.analyzed ? Math.max(1, report.page_count || 1) : 1;
    pages[file.id] = Array.from({ length: count }, (_, index) => index + 1);
  }
  return pages;
});

// 放大查看当前卡片的所有页，可自由缩放和拖拽。
const zoomImages = computed(() => {
  const file = zoomFile.value;
  if (!file) {
    return [];
  }
  const report = reports.value[file.id];
  const pages = previewPagesByFile.value[file.id] ?? [1];
  return pages.map((page) => ({
    src: previewUrl(file, report, page, 1400),
    label: pages.length > 1 ? `第 ${page} 页` : file.name,
  }));
});

const zoomInitial = computed(() => {
  const file = zoomFile.value;
  if (!file) {
    return 0;
  }
  const pages = previewPagesByFile.value[file.id] ?? [1];
  return Math.max(0, pages.indexOf(zoomPage.value));
});

function locksBody(): boolean {
  return props.lockBody !== false;
}

watch(
  () => props.open,
  (open) => {
    if (open) {
      void load();
      if (locksBody()) {
        document.body.style.overflow = 'hidden';
      }
      window.addEventListener('keydown', onKeydown);
    } else {
      if (locksBody()) {
        document.body.style.overflow = '';
      }
      window.removeEventListener('keydown', onKeydown);
    }
  },
);

// 后台 AI 每次保存草稿/最终结果都会更新 revision；弹窗打开时跟着刷新，
// 但不打断正在进行的保存或手动四角编辑。
watch(
  () =>
    props.files
      .map(
        (file) =>
          `${file.id}:${file.image?.revision ?? ''}:${file.image?.ai_status ?? ''}`,
      )
      .join('|'),
  () => {
    if (props.open && !saving.value && !cornerFile.value && !zoomFile.value) {
      // AI 处理中 revision 会频繁变化：静默刷新，保持当前网格和图片，
      // 等新预览加载完再替换，避免整屏回到 loading 状态。
      void load(true);
    }
  },
);

onBeforeUnmount(() => {
  if (locksBody()) {
    document.body.style.overflow = '';
  }
  window.removeEventListener('keydown', onKeydown);
});

function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Escape') {
    close();
  }
}

function preloadImage(src: string): Promise<void> {
  return new Promise((resolve) => {
    if (!src) {
      resolve();
      return;
    }
    const image = new Image();
    // 预览接口都在本机；加超时兜底，避免单张图卡住界面刷新。
    const finish = () => {
      window.clearTimeout(timer);
      resolve();
    };
    const timer = window.setTimeout(finish, 2000);
    image.onload = finish;
    image.onerror = finish;
    image.src = src;
  });
}

async function load(soft = false): Promise<void> {
  const seq = ++requestSeq;
  if (!soft) {
    // 首次打开才清空并显示 loading；AI 后台刷新保持当前内容。
    reports.value = {};
    failedPreviews.value = {};
    changed.value = false;
    loading.value = true;
  }
  error.value = '';
  try {
    const results = await Promise.all(
      images.value.map(async (file) => {
        try {
          return [file.id, await api.imageReport(file.id)] as const;
        } catch (value) {
          return [
            file.id,
            {
              file_id: file.id,
              analyzed: false,
              doc_type: 'photo',
              width: 0,
              height: 0,
              blur_score: null,
              brightness: 0,
              page_count: 1,
              mode: 'auto',
              rotation: 0,
              crop: false,
              split: false,
              split_available: false,
              corners: null,
              detected_corners: null,
              revision: file.image?.revision ?? '',
              actions: [],
              issues: [
                {
                  code: 'ai_pending',
                  severity: 'notice',
                  message: 'AI 状态暂时读不到，请稍后再看看。',
                },
              ],
              needs_attention: false,
              suggested: { crop: false, split: false, rotation: 0 },
              ai_status: 'queued',
              activity: '',
              verdict: null,
              reason: '',
              summary: '',
              warnings: [],
              ai_pending: true,
              hidden: false,
            } satisfies ImageReport,
          ] as const;
        }
      }),
    );
    if (seq !== requestSeq) {
      return;
    }
    const nextReports = Object.fromEntries(results);
    // 先把新版本的每一页预加载好，再替换 src，避免图片短暂空白。
    const preloads: Promise<void>[] = [];
    for (const file of images.value) {
      const report = nextReports[file.id];
      if (!report) {
        continue;
      }
      const count = report.analyzed
        ? Math.max(1, report.page_count || 1)
        : 1;
      for (let page = 1; page <= count; page += 1) {
        preloads.push(preloadImage(previewUrl(file, report, page)));
      }
    }
    await Promise.all(preloads);
    if (seq !== requestSeq) {
      return;
    }
    reports.value = nextReports;
  } finally {
    if (seq === requestSeq && !soft) {
      loading.value = false;
    }
  }
}

function close(): void {
  if (changed.value) {
    emit('changed');
  }
  emit('close');
}

async function patch(
  file: FileItem,
  payload: Parameters<typeof api.patchImageAdjustment>[1],
): Promise<void> {
  if (saving.value) {
    return;
  }
  saving.value = file.id;
  error.value = '';
  try {
    const updated = await api.patchImageAdjustment(file.id, payload);
    reports.value = { ...reports.value, [file.id]: updated };
    failedPreviews.value = { ...failedPreviews.value, [file.id]: false };
    changed.value = true;
  } catch (value) {
    error.value = value instanceof Error ? value.message : String(value);
  } finally {
    saving.value = null;
  }
}

function toggleMode(file: FileItem): void {
  const report = reports.value[file.id];
  if (!report) {
    return;
  }
  void patch(file, { mode: report.mode === 'auto' ? 'original' : 'auto' });
}

function rotate(file: FileItem): void {
  const report = reports.value[file.id];
  if (!report || report.mode !== 'auto') {
    return;
  }
  const next = ((report.rotation + 90) % 360) as 0 | 90 | 180 | 270;
  void patch(file, { rotation: next });
}

function toggleSplit(file: FileItem): void {
  const report = reports.value[file.id];
  if (!report) {
    return;
  }
  void patch(file, {
    mode: 'auto',
    split: report.split ? 'never' : 'always',
  });
}

function toggleCrop(file: FileItem): void {
  const report = reports.value[file.id];
  if (!report) {
    return;
  }
  void patch(file, { crop: report.crop ? 'none' : 'auto' });
}

function openCorners(file: FileItem): void {
  if (!reports.value[file.id]) {
    return;
  }
  cornerFile.value = file;
}

function openZoom(file: FileItem, page: number): void {
  if (failedPreviews.value[file.id]) {
    return;
  }
  zoomPage.value = page;
  zoomFile.value = file;
}

function closeZoom(): void {
  zoomFile.value = null;
}

async function onCornersSaved(): Promise<void> {
  await load(true);
  changed.value = true;
}

function closeCorners(): void {
  cornerFile.value = null;
}

async function setAll(mode: 'auto' | 'original'): Promise<void> {
  if (saving.value) {
    return;
  }
  saving.value = 'batch';
  error.value = '';
  try {
    for (const file of images.value) {
      try {
        const updated = await api.patchImageAdjustment(file.id, { mode });
        reports.value = { ...reports.value, [file.id]: updated };
      } catch (value) {
        error.value = value instanceof Error ? value.message : String(value);
        break;
      }
    }
    changed.value = true;
  } finally {
    saving.value = null;
  }
}

function previewUrl(
  file: FileItem,
  report?: ImageReport,
  page = 1,
  width = 520,
): string {
  if (!report?.analyzed) {
    return file.thumbnail_url;
  }
  return api.filePageUrl(
    file.id,
    page,
    width,
    report.mode === 'original' ? 'original' : 'processed',
    report.revision,
  );
}

function actionsText(report: ImageReport, file?: FileItem): string {
  if (report.mode === 'original') {
    return '按原图打印';
  }
  if (report.ai_pending) {
    return (
      file?.image?.activity?.trim() ||
      report.activity ||
      'AI 正在识别图片'
    );
  }
  if (report.verdict === 'clean') {
    return '白底黑字数字图，无需优化';
  }
  if (report.verdict === 'other') {
    return '非学习内容';
  }
  if (report.verdict === 'unreadable') {
    return '图片太模糊或太暗，建议重拍';
  }
  if (report.verdict === 'uncertain') {
    return 'AI 不确定，请预览确认';
  }
  if (report.summary) {
    return report.summary;
  }
  return report.actions.filter(Boolean).join(' · ') || '按原图打印';
}

async function rerun(file: FileItem): Promise<void> {
  if (saving.value || rerunning.value) {
    return;
  }
  rerunning.value = file.id;
  error.value = '';
  try {
    const updated = await api.rerunImageOptimize(file.id);
    reports.value = { ...reports.value, [file.id]: updated };
    failedPreviews.value = { ...failedPreviews.value, [file.id]: false };
    changed.value = true;
  } catch (value) {
    error.value = value instanceof Error ? value.message : String(value);
  } finally {
    rerunning.value = null;
  }
}

function visibleIssues(report: ImageReport) {
  return [...report.issues]
    .sort((a, b) => (a.severity === b.severity ? 0 : a.severity === 'confirm' ? -1 : 1))
    .slice(0, 2);
}

function canManualAdjust(report: ImageReport): boolean {
  return (
    report.verdict === 'printable' ||
    report.verdict === 'unreadable' ||
    report.verdict === 'uncertain'
  );
}

function markFailed(fileId: string): void {
  failedPreviews.value = { ...failedPreviews.value, [fileId]: true };
}
</script>

<template>
  <Teleport to="body">
    <Transition name="review-modal">
      <div v-if="open" class="overlay" @click.self="close">
        <section class="modal" role="dialog" aria-modal="true" aria-label="图片检查">
          <header class="modal-head">
            <div>
              <p class="eyebrow">图片检查</p>
              <h2>这几张打出来会是什么样</h2>
              <p class="sub">
                共 {{ images.length }} 张<template v-if="analyzedCount">
                  · AI 已识别 {{ analyzedCount }} 张</template><template
                  v-if="attentionCount"
                >
                  · {{ attentionCount }} 张建议看看</template
                >
              </p>
            </div>
            <button type="button" class="icon-button" aria-label="关闭" @click="close">
              ×
            </button>
          </header>

          <div v-if="images.length > 1" class="batch-bar">
            <span>AI 结果可以单张改，改完直接回到打印。</span>
            <div class="batch-actions">
              <button
                type="button"
                class="text-button"
                :disabled="saving !== null || rerunning !== null"
                @click="setAll('original')"
              >
                全部用原图
              </button>
              <button
                type="button"
                class="text-button strong"
                :disabled="saving !== null || rerunning !== null"
                @click="setAll('auto')"
              >
                全部用 AI 结果
              </button>
            </div>
          </div>

          <p v-if="error" class="error-line">{{ error }}</p>

          <div class="scroll-body">
            <Transition name="review-fade" mode="out-in">
              <div v-if="loading" key="loading" class="loading-block">
                <LoadingSpinner :size="30" label="正在检查图片" />
                <p>正在看看每张图片需不需要调整…</p>
              </div>

              <div v-else key="grid" class="review-grid">
              <article v-for="(file, index) in images" :key="file.id" class="review-card">
                <div class="thumb">
                  <div
                    v-if="!failedPreviews[file.id]"
                    class="page-strip"
                    :class="{ multi: previewPagesByFile[file.id].length > 1 }"
                  >
                    <button
                      v-for="page in previewPagesByFile[file.id]"
                      :key="page"
                      type="button"
                      class="page-cell"
                      title="点击放大查看（可缩放拖拽）"
                      :aria-label="`放大查看 ${file.name} 第 ${page} 页`"
                      @click="openZoom(file, page)"
                    >
                      <img
                        :src="previewUrl(file, reports[file.id], page)"
                        :alt="
                          previewPagesByFile[file.id].length > 1
                            ? `${file.name} 第 ${page} 页`
                            : file.name
                        "
                        loading="lazy"
                        @error="markFailed(file.id)"
                      />
                      <span
                        v-if="previewPagesByFile[file.id].length > 1"
                        class="page-no"
                      >
                        第 {{ page }} 页
                      </span>
                    </button>
                  </div>
                  <div v-else class="thumb-fallback">预览暂时打不开</div>
                  <span class="order">{{ index + 1 }}</span>
                  <span
                    v-if="reports[file.id]?.needs_attention"
                    class="attention-mark"
                    title="这张建议看看"
                  >
                    !
                  </span>
                  <span v-if="saving === file.id || rerunning === file.id" class="saving">
                    <LoadingSpinner
                      :size="16"
                      :label="rerunning === file.id ? 'AI 正在重新整理' : '正在保存调整'"
                    />
                  </span>
                </div>

                <div class="card-body">
                  <strong class="name" :title="file.name">{{ file.name }}</strong>

                  <template v-if="reports[file.id]">
                    <p class="actions">{{ actionsText(reports[file.id], file) }}</p>

                    <template v-if="reports[file.id].issues.length">
                      <p
                        v-for="issue in visibleIssues(reports[file.id])"
                        :key="issue.code"
                        class="issue"
                        :class="issue.severity"
                      >
                        {{ issue.message }}
                      </p>
                    </template>
                    <p v-else-if="reports[file.id].ai_pending" class="issue">
                      {{
                        file.image?.activity?.trim() ||
                        reports[file.id].activity ||
                        'AI 正在识别/整理图片，完成后会自动更新预览和页数。'
                      }}
                    </p>
                    <p v-else-if="!reports[file.id].analyzed" class="issue">
                      AI 还没有给出结果，请稍后再看看。
                    </p>
                    <p v-else-if="reports[file.id].verdict === 'other'" class="issue">
                      非学习内容，默认收起；如果确实需要打印，可以手动选择。
                    </p>
                    <p v-else class="issue ok">看起来没问题，可以直接打印。</p>

                    <div class="card-actions">
                      <button
                        type="button"
                        class="card-button"
                        :disabled="saving !== null || rerunning !== null"
                        @click="toggleMode(file)"
                      >
                        {{ reports[file.id].mode === 'auto' ? '用原图' : '恢复 AI 结果' }}
                      </button>
                      <button
                        type="button"
                        class="card-button"
                        :disabled="
                          saving !== null ||
                          rerunning !== null ||
                          reports[file.id].ai_pending
                        "
                        @click="rerun(file)"
                      >
                        {{ rerunning === file.id ? '正在重新整理…' : 'AI 重新优化' }}
                      </button>
                      <template
                        v-if="
                          reports[file.id].mode === 'auto' &&
                          canManualAdjust(reports[file.id]) &&
                          !reports[file.id].ai_pending
                        "
                      >
                        <button
                          type="button"
                          class="card-button"
                          :disabled="saving !== null || rerunning !== null"
                          @click="rotate(file)"
                        >
                          转一下{{ reports[file.id].rotation ? `（${reports[file.id].rotation}°）` : '' }}
                        </button>
                        <button
                          v-if="reports[file.id].suggested.split || reports[file.id].split || reports[file.id].split_available"
                          type="button"
                          class="card-button"
                          :disabled="saving !== null || rerunning !== null"
                          @click="toggleSplit(file)"
                        >
                          {{ reports[file.id].split ? '不拆分' : '拆成两页' }}
                        </button>
                        <button
                          v-if="reports[file.id].suggested.crop || reports[file.id].crop"
                          type="button"
                          class="card-button"
                          :disabled="saving !== null || rerunning !== null"
                          @click="toggleCrop(file)"
                        >
                          {{ reports[file.id].crop ? '不裁边' : '裁到纸边' }}
                        </button>
                        <button
                          type="button"
                          class="card-button"
                          :disabled="saving !== null || rerunning !== null"
                          @click="openCorners(file)"
                        >
                          {{ reports[file.id].corners ? '修改四角' : '手动四角' }}
                        </button>
                      </template>
                    </div>
                  </template>
                  <p v-else class="issue">分析还没完成，稍后再看看。</p>
                </div>
              </article>
              </div>
            </Transition>
          </div>

          <footer class="modal-foot">
            <p class="foot-note">调整只影响这台电脑上的打印，原图不会被修改。</p>
            <button type="button" class="done-button" :disabled="saving !== null" @click="close">
              完成
            </button>
          </footer>
        </section>
      </div>
    </Transition>
  </Teleport>

  <ImageCornersModal
    :open="cornerFile !== null"
    :file="cornerFile"
    :report="cornerFile ? reports[cornerFile.id] ?? null : null"
    @close="closeCorners"
    @saved="onCornersSaved"
  />

  <ImageZoomModal
    :open="zoomFile !== null"
    :title="zoomFile?.name ?? ''"
    :images="zoomImages"
    :initial="zoomInitial"
    @close="closeZoom"
  />
</template>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  z-index: 95;
  display: grid;
  place-items: center;
  padding: 20px;
  background: rgba(16, 42, 72, 0.45);
  backdrop-filter: blur(2px);
}

.modal {
  width: min(980px, 95vw);
  max-height: 92vh;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 20px 22px;
  border-radius: 16px;
  background: #fbfdff;
  box-shadow: 0 24px 70px rgba(12, 45, 90, 0.3);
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

.sub {
  margin: 5px 0 0;
  font-size: 12.5px;
  color: #7089a3;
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

.batch-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 10px;
  border-radius: 8px;
  background: #f2f8ff;
  color: #5f7f9f;
  font-size: 12px;
}

.batch-actions {
  display: flex;
  align-items: center;
  gap: 12px;
}

.text-button {
  border: none;
  background: transparent;
  padding: 0;
  color: #6f89a3;
  font-size: 12.5px;
  cursor: pointer;
}

.text-button.strong {
  color: #2f7cf6;
  font-weight: 600;
}

.text-button:disabled,
.card-button:disabled,
.done-button:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.error-line {
  margin: 0;
  padding: 8px 10px;
  border-radius: 8px;
  background: #fff1f0;
  border: 1px solid #f3c9c4;
  color: #b0392c;
  font-size: 12.5px;
}

.scroll-body {
  min-height: 0;
  overflow-y: auto;
  padding-right: 4px;
}

.loading-block {
  display: grid;
  place-items: center;
  align-content: center;
  gap: 10px;
  min-height: 220px;
  color: #8aa3bd;
  font-size: 13px;
}

.review-grid {
  display: grid;
  /* 980px 弹窗内容区约 936px：4 列（每列约 225px），窄屏自动降为 3/2/1 列。 */
  grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
  gap: 12px;
}

.review-card {
  display: flex;
  flex-direction: column;
  border: 1px solid #e3eefb;
  border-radius: 12px;
  background: #fff;
  overflow: hidden;
}

.thumb {
  position: relative;
  aspect-ratio: 210 / 297;
  height: auto;
  background: #eef5ff;
  display: grid;
  place-items: center;
  overflow: hidden;
}

.page-strip {
  width: 100%;
  height: 100%;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
  gap: 6px;
  padding: 6px;
}

/* 拆页后每页各占一格：2 页并排，3~4 页排成两列。 */
.page-strip.multi {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-auto-rows: minmax(0, 1fr);
}

.page-cell {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 3px;
  min-width: 0;
  min-height: 0;
  padding: 0;
  border: none;
  border-radius: 6px;
  background: transparent;
  font: inherit;
  color: inherit;
  cursor: zoom-in;
  overflow: hidden;
}

.page-cell img {
  display: block;
  width: auto;
  height: auto;
  max-width: 100%;
  max-height: 100%;
  object-fit: contain;
  background: #f8fbff;
}

.page-cell:hover img {
  box-shadow: 0 2px 10px rgba(25, 70, 130, 0.22);
}

.page-strip.multi .page-cell img {
  max-height: calc(100% - 18px);
}

.page-no {
  flex: none;
  padding: 0 6px;
  border-radius: 999px;
  background: rgba(16, 42, 72, 0.62);
  color: #fff;
  font-size: 10px;
  line-height: 1.7;
  white-space: nowrap;
}

.thumb-fallback {
  color: #8aa3bd;
  font-size: 12px;
}

.order {
  position: absolute;
  left: 7px;
  bottom: 7px;
  min-width: 20px;
  padding: 1px 6px;
  border-radius: 999px;
  background: rgba(16, 42, 72, 0.6);
  color: #fff;
  font-size: 11px;
  line-height: 1.6;
}

.attention-mark {
  position: absolute;
  top: 7px;
  left: 7px;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: #e8a33a;
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  box-shadow: 0 1px 4px rgba(160, 100, 20, 0.3);
}

.saving {
  position: absolute;
  inset: 0;
  display: grid;
  place-items: center;
  background: rgba(255, 255, 255, 0.66);
}

.card-body {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 10px 11px 11px;
  min-width: 0;
}

.name {
  font-size: 13px;
  color: #1b3550;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.actions {
  margin: 0;
  font-size: 11.5px;
  color: #3f7f62;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.issue {
  margin: 0;
  padding: 5px 7px;
  border-radius: 6px;
  background: #f4f8fd;
  color: #5f7f9f;
  font-size: 11.5px;
  line-height: 1.5;
}

.issue.confirm {
  background: #fff8e8;
  border: 1px solid #f4dfae;
  color: #8a5a12;
}

.issue.notice {
  background: #f4f8fd;
  color: #5f7f9f;
}

.issue.ok {
  background: #eefbf4;
  color: #1f8f5f;
}

.card-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 3px;
}

.card-button {
  height: 27px;
  padding: 0 9px;
  border: 1px solid #dce8f6;
  border-radius: 6px;
  background: #fff;
  color: #4b6f92;
  font-size: 11.5px;
  cursor: pointer;
}

.card-button:hover {
  border-color: #a9cdf8;
  background: #f5faff;
  color: #2f7cf6;
}

.modal-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-top: 2px;
}

.foot-note {
  margin: 0;
  font-size: 11.5px;
  color: #8299b1;
}

.done-button {
  height: 40px;
  padding: 0 24px;
  border: none;
  border-radius: 9px;
  background: #22b573;
  color: #fff;
  font-size: 14px;
  font-weight: 700;
  cursor: pointer;
}

.review-fade-enter-active,
.review-fade-leave-active {
  transition: opacity 0.18s ease;
}

.review-fade-enter-from,
.review-fade-leave-to {
  opacity: 0;
}

.review-modal-enter-active,
.review-modal-leave-active {
  transition: opacity 0.18s ease;
}

.review-modal-enter-active .modal,
.review-modal-leave-active .modal {
  transition: transform 0.18s ease;
}

.review-modal-enter-from,
.review-modal-leave-to {
  opacity: 0;
}

.review-modal-enter-from .modal,
.review-modal-leave-to .modal {
  transform: translateY(10px) scale(0.98);
}

@media (max-width: 640px) {
  .modal {
    padding: 16px;
  }

  .batch-bar {
    flex-wrap: wrap;
  }

  .thumb {
    aspect-ratio: 210 / 297;
    height: auto;
  }
}
</style>
