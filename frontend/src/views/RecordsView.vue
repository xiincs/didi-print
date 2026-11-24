<script setup lang="ts">
import { computed, onMounted } from 'vue';
import AppIcon from '../components/AppIcon.vue';
import LoadingSpinner from '../components/LoadingSpinner.vue';
import { useAppStore } from '../stores/app';
import { formatDateTime, jobStatusText } from '../utils/format';
import type { PrintJob } from '../types';

const store = useAppStore();

onMounted(() => {
  void store.loadJobs();
});

const submitted = computed(() => store.jobs.filter((job) => job.status === 'submitted').length);
const failed = computed(() => store.jobs.filter((job) => job.status === 'failed').length);

function tone(status: string): string {
  if (status === 'failed') {
    return 'bad';
  }
  if (status === 'submitted' || status === 'created') {
    return 'warn';
  }
  if (status === 'completed') {
    return 'ok';
  }
  return 'neutral';
}

function fileCount(job: PrintJob): string {
  if (job.file_ids.length === 0) {
    return '定制内容';
  }
  return job.file_ids.length === 1 ? '1 个文件' : `${job.file_ids.length} 个文件`;
}
</script>

<template>
  <div class="page">
    <header class="page-head">
      <div>
        <p class="eyebrow">打印记录</p>
        <h1>最近的打印任务</h1>
        <p class="sub">这里记录每一次确认、提交和结果；失败任务会说明下一步。</p>
      </div>
      <button type="button" class="ghost-button" @click="store.loadJobs()">
        <LoadingSpinner v-if="store.jobsLoading" :size="15" label="正在刷新打印记录" />
        <AppIcon v-else name="records" :size="18" />
        刷新
      </button>
    </header>

    <section class="stats">
      <div class="stat-card">
        <span>任务总数</span>
        <strong>{{ store.jobs.length }}</strong>
      </div>
      <div class="stat-card">
        <span>已发送</span>
        <strong>{{ submitted }}</strong>
      </div>
      <div class="stat-card">
        <span>失败</span>
        <strong>{{ failed }}</strong>
      </div>
    </section>

    <section class="list-card">
      <div v-if="store.jobsLoading && !store.jobs.length" class="empty">
        <LoadingSpinner :size="30" label="正在读取打印记录" />
        <p>正在读取打印记录…</p>
      </div>
      <div v-else-if="store.jobs.length === 0" class="empty">
        <AppIcon name="records" :size="44" />
        <p>还没有打印记录。打印成功后会显示在这里。</p>
      </div>
      <ul v-else class="job-list">
        <li v-for="job in store.jobs" :key="job.id" class="job-item">
          <div class="job-main">
            <div class="job-title">
              <span class="job-dot" :class="tone(job.status)"></span>
              <strong>{{ jobStatusText[job.status] || job.status }}</strong>
              <span class="chip">{{ fileCount(job) }}</span>
            </div>
            <p class="job-meta">
              {{ formatDateTime(job.created_at) }} · {{ job.printer_name || '默认打印机' }} ·
              {{ job.backend === 'mock' ? '模拟打印' : 'Windows 打印' }}
            </p>
            <p v-if="job.error" class="job-error">{{ job.error }}</p>
          </div>
          <div class="job-side">
            <span class="job-id">#{{ job.id.slice(0, 8) }}</span>
          </div>
        </li>
      </ul>
    </section>
  </div>
</template>

<style scoped>
.page {
  max-width: 1380px;
  margin: 0 auto;
  padding: 16px 24px;
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.page-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}

.eyebrow {
  margin: 0 0 8px;
  font-size: 12px;
  letter-spacing: 0.2em;
  color: #4a80c0;
  font-weight: 600;
}

.page-head h1 {
  margin: 0;
  font-size: 30px;
  color: #143253;
}

.sub {
  margin: 8px 0 0;
  color: #6b859e;
  font-size: 13.5px;
}

.ghost-button {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  border: 1px solid #dfeafa;
  background: #fff;
  color: #3f6f9f;
  border-radius: 8px;
  padding: 9px 14px;
  font-size: 13px;
  cursor: pointer;
}

.stats {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 14px;
}

.stat-card {
  background: #fff;
  border: 1px solid rgba(90, 150, 225, 0.14);
  border-radius: 10px;
  padding: 18px 20px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.stat-card span {
  font-size: 12.5px;
  color: #8299b1;
}

.stat-card strong {
  font-size: 28px;
  color: #17324d;
}

.list-card {
  background: rgba(255, 255, 255, 0.9);
  border: 1px solid rgba(90, 150, 225, 0.14);
  border-radius: 12px;
  padding: 12px;
}

.empty {
  min-height: 260px;
  display: grid;
  place-items: center;
  align-content: center;
  gap: 10px;
  color: #96acc3;
}

.empty p {
  margin: 0;
  font-size: 13px;
}

.job-list {
  list-style: none;
  margin: 0;
  padding: 0;
}

.job-item {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  padding: 16px;
  border-radius: 8px;
}

.job-item + .job-item {
  border-top: 1px solid #eff5fb;
}

.job-title {
  display: flex;
  align-items: center;
  gap: 9px;
  color: #1c3855;
}

.job-dot {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: #a4b4c6;
}

.job-dot.ok {
  background: #2cc077;
}

.job-dot.warn {
  background: #f0a23a;
}

.job-dot.bad {
  background: #ec5b5b;
}

.chip {
  padding: 2px 9px;
  border-radius: 6px;
  background: #f1f7ff;
  color: #5f81a7;
  font-size: 11px;
}

.job-meta {
  margin: 7px 0 0;
  font-size: 12px;
  color: #849bb3;
}

.job-error {
  margin: 7px 0 0;
  font-size: 12px;
  color: #c0392b;
  white-space: pre-wrap;
}

.job-id {
  font-family: ui-monospace, 'Cascadia Mono', monospace;
  font-size: 11px;
  color: #9ab0c6;
}

@media (max-width: 720px) {
  .page {
    padding: 16px;
  }

  .stats {
    grid-template-columns: 1fr;
  }

  .page-head {
    flex-direction: column;
  }
}
</style>
