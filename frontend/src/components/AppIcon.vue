<script setup lang="ts">
const icons: Record<string, string> = {
  home: '<path d="M3 10.8 12 3l9 7.8"/><path d="M5 9.5V21h5v-6h4v6h5V9.5"/>',
  records:
    '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/>',
  help:
    '<circle cx="12" cy="12" r="9"/><path d="M9.4 9a2.6 2.6 0 1 1 4.3 2c-.9.7-1.7 1.3-1.7 2.6"/><circle cx="12" cy="17.2" r="0.9" fill="currentColor" stroke="none"/>',
  settings:
    '<circle cx="12" cy="12" r="3.2"/><path d="M19.4 15a1.7 1.7 0 0 0 .34 1.87l.06.06-2.83 2.83-.06-.06A1.7 1.7 0 0 0 15 19.4a1.7 1.7 0 0 0-1 .6 1.7 1.7 0 0 0-.4 1.1V21h-4v-.09A1.7 1.7 0 0 0 8.6 19.4a1.7 1.7 0 0 0-1.87.34l-.06.06-2.83-2.83.06-.06A1.7 1.7 0 0 0 4.6 15a1.7 1.7 0 0 0-.6-1 1.7 1.7 0 0 0-1.1-.4H3v-4h.09A1.7 1.7 0 0 0 4.6 8.6a1.7 1.7 0 0 0-.34-1.87l-.06-.06 2.83-2.83.06.06A1.7 1.7 0 0 0 9 4.6a1.7 1.7 0 0 0 1-.6 1.7 1.7 0 0 0 .4-1.1V3h4v.09A1.7 1.7 0 0 0 15.4 4.6a1.7 1.7 0 0 0 1.87-.34l.06-.06 2.83 2.83-.06.06A1.7 1.7 0 0 0 19.4 9c.1.38.32.72.6 1 .3.28.7.42 1.1.4H21v4h-.09a1.7 1.7 0 0 0-1.51.6Z"/>',
  printer:
    '<path d="M7 8V3h10v5"/><rect x="4" y="8" width="16" height="9" rx="2"/><path d="M7 14h10v7H7z"/><circle cx="17" cy="11" r="1" fill="currentColor" stroke="none"/>',
  file: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v5h5"/>',
  pages:
    '<rect x="8" y="3" width="12" height="16" rx="2"/><path d="M16 21H6a2 2 0 0 1-2-2V7"/>',
  check: '<path d="m5 12 4 4L19 6"/>',
  spark:
    '<path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M18.4 5.6l-2.8 2.8M8.4 15.6l-2.8 2.8"/>',
  clock:
    '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.5 2"/>',
  image:
    '<rect x="3.5" y="5" width="17" height="14" rx="2.5"/><circle cx="9" cy="10" r="1.4"/><path d="m4.5 17 4.7-4.6 3.3 3.2 2.5-2.4 4.5 3.8"/>',
  folder:
    '<path d="M3.5 7.5A2.5 2.5 0 0 1 6 5h4l2 2.2h6A2.5 2.5 0 0 1 20.5 9.7v7.8a2.5 2.5 0 0 1-2.5 2.5H6a2.5 2.5 0 0 1-2.5-2.5Z"/>',
  search:
    '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4 4"/>',
  bulb:
    '<path d="M9 18h6"/><path d="M10 21h4"/><path d="M8.4 14.5a6 6 0 1 1 7.2 0c-.8.6-1.2 1.2-1.2 2.1H9.6c0-.9-.4-1.5-1.2-2.1Z"/>',
  wifi:
    '<path d="M4 9a12 12 0 0 1 16 0"/><path d="M7 12.4a8 8 0 0 1 10 0"/><path d="M10 15.7a4 4 0 0 1 4 0"/><circle cx="12" cy="19" r="0.9" fill="currentColor" stroke="none"/>',
  portrait:
    '<rect x="7" y="3.5" width="10" height="17" rx="2"/>',
  landscape:
    '<rect x="3.5" y="7" width="17" height="10" rx="2"/>',
  palette:
    '<circle cx="12" cy="12" r="9"/><circle cx="8" cy="10" r="1" fill="currentColor" stroke="none"/><circle cx="12" cy="7.5" r="1" fill="currentColor" stroke="none"/><circle cx="16" cy="10" r="1" fill="currentColor" stroke="none"/><circle cx="14" cy="15" r="1" fill="currentColor" stroke="none"/>',
  chevron:
    '<path d="m6 9.5 6 6 6-6"/>',
  expand:
    '<path d="M4 9V4h5"/><path d="M20 9V4h-5"/><path d="M4 15v5h5"/><path d="M20 15v5h-5"/>',
};

const props = withDefaults(defineProps<{ name: string; size?: number }>(), { size: 22 });
</script>

<template>
  <svg
    :width="props.size"
    :height="props.size"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    stroke-width="1.7"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    v-html="icons[props.name] || icons.file"
  />
</template>
