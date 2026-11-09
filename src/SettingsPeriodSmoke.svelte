<script lang="ts">
 import { setContext } from 'svelte';
 import { writable } from 'svelte/store';
 import i18next from 'i18next';
 import en from './lib/i18n/locales/en-US/translation.json';
 import zh from './lib/i18n/locales/zh-CN/translation.json';
 import { user } from './lib/stores';
 import SettingsModal from './lib/components/chat/SettingsModal.svelte';
 const language = new URLSearchParams(location.search).get('lang') || 'en-US';
 const instance = i18next.createInstance();
 instance.init({ lng: language, resources: { 'en-US': {translation: en}, 'zh-CN': {translation: zh} }, initImmediate: false, returnEmptyString: false, interpolation: {escapeValue: false} });
 setContext('i18n', writable(instance));
 user.set({id:'fixture',name:'Test',role:'user',credit:40,permissions:{}} as any);
 let show: any = 'general';
</script>
<SettingsModal bind:show />
