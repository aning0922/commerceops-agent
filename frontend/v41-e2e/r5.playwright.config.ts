import {defineConfig} from '@playwright/test';

// A5 live evidence: real owned API/PG + real Next server, driven by env-provided origins only.
const web=process.env.R5_WEB_ORIGIN;
if(!web) throw new Error('Explicit owned R5 Web origin required');
export default defineConfig({
  testDir:'.',testMatch:['r5.live.spec.ts'],timeout:240000,workers:1,retries:0,forbidOnly:true,
  reporter:[['list']],
  use:{headless:true,baseURL:web,trace:'off',video:'off',screenshot:'off',reducedMotion:'reduce'},
});
