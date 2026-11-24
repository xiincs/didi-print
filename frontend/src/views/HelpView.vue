<script setup lang="ts">
import AppIcon from '../components/AppIcon.vue';

const commands = [
  { say: '打印', note: '打印最新收到的一批文件' },
  { say: '打印两份', note: '改份数；也可以说彩色、双面、A5' },
  { say: '只打第 2 张', note: '文件不确定时按编号选择' },
  { say: '打印数学作业', note: '按文件名里的科目查找' },
  { say: '取消 / 状态 / 帮助', note: '随时可用，不依赖网络' },
];

const steps = [
  { title: '等文件出现', body: '微信收到老师发的作业后，电脑上会自动出现文件卡片。' },
  { title: '确认设置', body: '默认 A4、黑白、单面、1 份；要改就直接说“两份”“彩色”。' },
  { title: '点“确认打印”', body: '打印前一定会确认；发送后到打印机旁取纸。' },
];

const troubleshoot = [
  { title: '打印机没反应', body: '先看电源、USB 线和纸张；弄好后说“继续”，不要反复点打印。' },
  { title: '照片有点糊', body: '让老师发原图，或重新拍一张；也可以先预览再决定是否打印。' },
  { title: '微信没有新文件', body: '确认家中电脑微信已登录、开启了“自动下载文件/图片”；也可以把文件放进“打印收件箱”。' },
];
</script>

<template>
  <div class="page">
    <header class="page-head">
      <p class="eyebrow">帮助中心</p>
      <h1>打印作业，只要三步</h1>
      <p class="sub">不用找目录、不用调驱动；有不确定的地方，直接说一句话。</p>
    </header>

    <section class="steps">
      <article v-for="(step, index) in steps" :key="step.title" class="step-card">
        <span class="step-no">{{ index + 1 }}</span>
        <h2>{{ step.title }}</h2>
        <p>{{ step.body }}</p>
      </article>
    </section>

    <section class="grid">
      <article class="card">
        <div class="card-title">
          <AppIcon name="spark" :size="20" />
          <h2>可以这样说</h2>
        </div>
        <ul class="command-list">
          <li v-for="item in commands" :key="item.say">
            <code>{{ item.say }}</code>
            <span>{{ item.note }}</span>
          </li>
        </ul>
      </article>

      <article class="card">
        <div class="card-title">
          <AppIcon name="help" :size="20" />
          <h2>遇到问题怎么办</h2>
        </div>
        <dl class="faq">
          <div v-for="item in troubleshoot" :key="item.title">
            <dt>{{ item.title }}</dt>
            <dd>{{ item.body }}</dd>
          </div>
        </dl>
      </article>
    </section>

    <section class="notice">
      <AppIcon name="printer" :size="22" />
      <p>
        本机页面只在家庭局域网内可访问。作业文件不会上传云端；古诗等个性化内容只把必要文本发送给
        DeepSeek。
      </p>
    </section>
  </div>
</template>

<style scoped>
.page {
  max-width: 1100px;
  margin: 0 auto;
  padding: 30px 28px;
  display: flex;
  flex-direction: column;
  gap: 20px;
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
  font-size: 32px;
  color: #143253;
}

.sub {
  margin: 8px 0 0;
  color: #6b859e;
  font-size: 13.5px;
}

.steps {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
}

.step-card {
  background: linear-gradient(155deg, #f4f9ff, #e8f2ff);
  border: 1px solid rgba(90, 150, 225, 0.16);
  border-radius: 20px;
  padding: 22px;
}

.step-no {
  width: 30px;
  height: 30px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: #2f7cf6;
  color: #fff;
  font-weight: 700;
}

.step-card h2 {
  margin: 14px 0 8px;
  font-size: 18px;
  color: #17324d;
}

.step-card p {
  margin: 0;
  color: #627e9a;
  font-size: 13px;
  line-height: 1.8;
}

.grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

.card {
  background: #fff;
  border: 1px solid rgba(90, 150, 225, 0.14);
  border-radius: 20px;
  padding: 22px;
  box-shadow: 0 12px 28px rgba(32, 90, 170, 0.06);
}

.card-title {
  display: flex;
  align-items: center;
  gap: 9px;
  color: #2f7cf6;
}

.card-title h2 {
  margin: 0;
  font-size: 18px;
  color: #17324d;
}

.command-list {
  list-style: none;
  margin: 16px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 11px;
}

.command-list li {
  display: flex;
  align-items: baseline;
  gap: 12px;
  font-size: 13px;
  color: #6c87a2;
}

.command-list code {
  flex: 0 0 132px;
  padding: 5px 9px;
  border-radius: 8px;
  background: #f2f7ff;
  color: #2d5f96;
  font-family: inherit;
  font-size: 12.5px;
}

.faq {
  margin: 16px 0 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.faq dt {
  font-size: 13.5px;
  font-weight: 700;
  color: #24415f;
}

.faq dd {
  margin: 5px 0 0;
  font-size: 12.5px;
  line-height: 1.75;
  color: #6c87a2;
}

.notice {
  display: flex;
  align-items: center;
  gap: 13px;
  padding: 16px 20px;
  border-radius: 16px;
  background: #f6faff;
  border: 1px solid #e3eefb;
  color: #5c7b9a;
}

.notice p {
  margin: 0;
  font-size: 12.5px;
  line-height: 1.7;
}

@media (max-width: 860px) {
  .page {
    padding: 16px;
  }

  .steps,
  .grid {
    grid-template-columns: 1fr;
  }

  .command-list li {
    flex-direction: column;
    gap: 4px;
  }
}
</style>
