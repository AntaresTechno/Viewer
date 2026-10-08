<script setup lang="ts">
import AppDialogHost from "@/components/AppDialogHost.vue";
</script>

<template>
  <router-view v-slot="{ Component, route }"><component :is="Component" :key="route.path === '/reader' ? `${route.path}:${route.query.id || route.query.book || ''}` : undefined" /></router-view>
  <AppDialogHost />
</template>
