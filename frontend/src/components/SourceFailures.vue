<script setup lang="ts">
defineProps<{ errors: { message: string; originName?: string }[] }>();
function reason(message: string) {
  if (/验证码|人机验证|captcha|cloudflare/i.test(message)) return "需要验证，或验证未完成";
  if (/timeout|timed out|超时/i.test(message)) return "请求超时";
  if (/connect|network|dns|ssl|网络|连接/i.test(message)) return "无法连接书源";
  if (/HTTP.*(403|429)|限流|禁止访问/i.test(message)) return "书源限制访问";
  if (/取消|cancel/i.test(message)) return "操作已取消";
  return "书源请求或规则执行失败";
}
</script>

<template>
  <details class="source-failures">
    <summary>{{ errors.length }} 个书源未完成请求 · 查看原因</summary>
    <ul>
      <li v-for="(error, index) in errors" :key="index">
        <strong>{{ error.originName || "书源" }}</strong
        >：{{ reason(error.message) }}
        <details
          ><summary>诊断信息</summary><pre>{{ error.message }}</pre>
        </details>
      </li>
    </ul>
  </details>
</template>

<style scoped>
.source-failures {
  margin: 12px 0;
  font-size: 13px;
  color: var(--m-color-on-surface);
}
summary {
  cursor: pointer;
  padding: 10px 0;
}
ul {
  padding-left: 20px;
  max-height: 280px;
  overflow: auto;
}
li {
  margin-bottom: 8px;
  overflow-wrap: anywhere;
}
pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  font-size: 12px;
}
</style>
