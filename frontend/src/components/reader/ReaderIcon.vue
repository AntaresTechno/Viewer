<script setup lang="ts">
defineProps<{ name: string }>();
const paths: Record<string, string> = {
  back: "m15 18-6-6 6-6",
  left: "m14 18-6-6 6-6",
  right: "m10 6 6 6-6 6",
  close: "m6 6 12 12M6 18 18 6",
  menu: "M4 6h16M4 12h16M4 18h16",
  settings: "M4 7h16M4 17h16M8 4v6M16 14v6",
  search: "M21 21l-5-5M18 10a8 8 0 1 1-16 0 8 8 0 0 1 16 0",
  bookmark: "M6 4h12v17l-6-4-6 4z",
  full: "M8 3H3v5M16 3h5v5M3 16v5h5M21 16v5h-5",
  focus: "M3 8V3h5M16 3h5v5M21 16v5h-5M8 21H3v-5M8 12h8",
  info: "M12 11v6M12 7h.01M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0",
  refresh: "M20 7v5h-5M4 17v-5h5M6 7a7 7 0 0 1 12-2l2 2M18 17a7 7 0 0 1-12 2l-2-2",
  sun: "M12 3v2M12 19v2M3 12h2M19 12h2M5 5l1.5 1.5M17.5 17.5 19 19M5 19l1.5-1.5M17.5 6.5 19 5M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0",
  check: "m5 12 4 4L19 6",
  trash: "M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7M14 10v7",
  book: "M12 5v16M12 5C8 2 4 3 3 4v15c3-1 6-1 9 2M12 5c4-3 8-2 9-1v15c-3-1-6-1-9 2",
};
</script>
<template>
  <svg
    viewBox="0 0 24 24"
    width="20"
    height="20"
    fill="none"
    stroke="currentColor"
    stroke-width="1.7"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
  >
    <path :d="paths[name] || paths.book" />
  </svg>
</template>
