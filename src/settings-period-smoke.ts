import './tailwind.css';
import './app.css';
import App from './SettingsPeriodSmoke.svelte';
import { mount } from 'svelte';
localStorage.token = 'isolated-browser-fixture';
mount(App, { target: document.getElementById('app')! });
