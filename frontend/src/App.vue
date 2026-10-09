<script setup lang="ts">
import AppDialogHost from "@/components/AppDialogHost.vue";
import RuleVerificationHost from "@/components/RuleVerificationHost.vue";
</script>

<template>
  <RuleVerificationHost />
  <router-view v-slot="{ Component, route }"><component :is="Component" :key="route.path === '/reader' ? `${route.path}:${route.query.id || route.query.book || ''}` : undefined" /></router-view>
  <AppDialogHost />
</template>
