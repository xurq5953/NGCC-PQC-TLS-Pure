import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import path from 'node:path';
const root = fileURLToPath(new URL('../../', import.meta.url)), fixture = fileURLToPath(new URL('./', import.meta.url));
const require = createRequire(path.join(root, 'web/package.json'));
const load = name => import(pathToFileURL(require.resolve(name)).href);
const { createServer } = await load('vite'), { default:vue } = await load('@vitejs/plugin-vue');
const { default:uno } = await load('unocss/vite'), { presetWind3 } = await load('unocss');
const binding = JSON.parse(await readFile(path.join(root,'.plan/repo_binding.local.json'),'utf8'));
const browserRoot = path.join(binding.runtime_data_root,'framework/p08-stage');
process.env.PLAYWRIGHT_BROWSERS_PATH ??= path.join(browserRoot,'browsers');
const { chromium, expect } = require('@playwright/test');
const output = path.join(root,'.runtime/financial-review'); await mkdir(output,{recursive:true});
const server = await createServer({ configFile:false, root:fixture, cacheDir:path.join(output,'vite-cache'),
  resolve:{alias:[{find:/^.*(?:\/|^)control-api$/,replacement:path.join(fixture,'control.js')},{find:'@/store/modules/theme',replacement:'virtual:review-theme'},{find:'@/locales',replacement:'virtual:review-locales'},{find:'@',replacement:path.join(root,'web/src')}]},
  plugins:[vue(),uno({configFile:false,presets:[presetWind3()]}),{name:'financial-review-deps',resolveId(id){if(id==='virtual:review-theme')return '\0theme';if(id==='virtual:review-locales')return '\0locales';if(!id.startsWith('.')&&!id.startsWith('/')&&!id.startsWith('\0')&&!id.startsWith('virtual:')){try{return require.resolve(id);}catch{}}},load(id){if(id==='\0theme')return 'export const useThemeStore=()=>({darkMode:false,themeColor:"#087f83"});';if(id==='\0locales')return `import messages from ${JSON.stringify(path.join(root,'web/src/locales/langs/zh-cn.ts'))};export const $t=key=>key.split('.').reduce((v,p)=>v[p],messages);`;}}],
  server:{host:'127.0.0.1',port:0,fs:{allow:[root]}},define:{'import.meta.env.VITE_PQC_PAYMENT_ENABLED':'"true"','import.meta.env.VITE_PQC_LEGACY_HISTORY_ENABLED':'"false"'} });
let browser;
try {
  await server.listen(); const origin = `http://127.0.0.1:${server.httpServer.address().port}`;
  browser = await chromium.launch({headless:true,args:['--no-proxy-server'],env:{...process.env,LD_LIBRARY_PATH:path.join(browserRoot,'browser-libs/usr/lib/x86_64-linux-gnu'),FONTCONFIG_FILE:path.join(browserRoot,'browser-fonts/fonts.conf')}});
  const context = await browser.newContext({viewport:{width:1440,height:1000},locale:'zh-CN',permissions:['clipboard-read','clipboard-write']});
  await context.route('**/*',r=>new URL(r.request().url()).origin===origin?r.continue():r.abort());
  const page = await context.newPage(), errors=[]; page.on('pageerror',e=>errors.push(e.message));page.on('console',msg=>{if(msg.type()==='error')errors.push(msg.text());});
  const shot = name=>page.screenshot({path:path.join(output,`${name}.png`),fullPage:true,animations:'disabled'});
  const noOverflow = async()=>{const layout=await page.evaluate(()=>({width:innerWidth,scroll:document.documentElement.scrollWidth,offenders:[...document.querySelectorAll('.financial-business *')].filter(e=>e.getBoundingClientRect().right>innerWidth+1&&e.getBoundingClientRect().width>0).map(e=>({tag:e.tagName,cls:e.className,right:e.getBoundingClientRect().right,width:e.getBoundingClientRect().width})).slice(0,18)}));if(layout.scroll>layout.width){await shot('overflow');console.log(JSON.stringify(layout));}assert.equal(layout.scroll<=layout.width,true,'Page horizontal overflow');};
  const tlsSnapshot = ()=>page.evaluate(()=>{const s=window.__financialStore;return JSON.stringify([s.tlsMode,s.tlsBackendId,s.securityLevel,s.classicalGroup,s.selectedAuthenticationIds,s.selectedKeyEstablishmentIds]);});
  await page.goto(`${origin}/pqc/payment/workbench`);
  await expect(page.getByRole('heading',{name:'金融业务设置',exact:true})).toBeVisible();
  await page.evaluate(()=>{const s=window.__financialStore;s.selectedAuthenticationIds=["auth-ecdsa-p256"];s.selectedKeyEstablishmentIds=["ke-nist-mlkem768"];s.classicalGroup="p256";}); const tls=await tlsSnapshot();
  await page.evaluate(()=>{window.__persistentSidebar=document.querySelector('.sidebar');window.__persistentHeader=document.querySelector('.topbar');window.__navigationMarker=crypto.randomUUID();});
  const navigationMarker=await page.evaluate(()=>window.__navigationMarker);
  for(const [label,step] of [['TLS 设置','tls'],['实验结果','results'],['业务设置','business']]) {
    await page.locator('.sidebar').getByRole('link',{name:label,exact:true}).click();
    await expect(page.locator('.tls-design')).toHaveAttribute('data-workspace-page',step);
    assert.equal(await page.evaluate(()=>document.querySelector('.sidebar')===window.__persistentSidebar),true,'Sidebar was recreated');
    assert.equal(await page.evaluate(()=>document.querySelector('.topbar')===window.__persistentHeader),true,'Header was recreated');
    assert.equal(await page.evaluate(()=>window.__navigationMarker),navigationMarker,'Document reloaded');
    await expect(page.locator('.sidebar')).toHaveCount(1);
    if(step==='tls'){await page.setViewportSize({width:390,height:844});await expect(page.getByTestId('pqc-experiment-start')).toBeInViewport();await noOverflow();await page.setViewportSize({width:1440,height:1000});}
  }
  await expect(page.getByRole('heading',{name:'金融业务设置',exact:true})).toBeVisible();
  await expect(page.locator('tbody tr')).toHaveCount(5); await expect(page.locator('.summary-row').nth(2)).toContainText('1,024 B');
  await shot('payment-desktop'); await noOverflow();
  const reference=await context.newPage(); await reference.goto(`${origin}/@fs/${path.join(root,'.runtime/financial-reference.html')}`); await reference.screenshot({path:path.join(output,'reference-desktop.png'),fullPage:true}); await reference.close();
  await page.locator('#origin').fill('合成演示企业');
  await page.locator('#template').selectOption('salary'); await expect(page.locator('tbody')).toContainText('合成演示企业');
  await page.locator('#granularity').selectOption('4'); await page.locator('#payload-size').selectOption('512');
  await expect(page.getByTestId('pqc-business-next')).toBeDisabled(); await expect(page.locator('.payload-error').first()).toContainText('更大档位');
  await page.locator('#payload-size').selectOption('2048'); await expect(page.getByTestId('pqc-business-next')).toBeEnabled();
  await page.locator('[data-scene="clearing"]').click(); await expect(page.locator('label[for="origin"]')).toHaveText('发送机构');
  await page.locator('#granularity').selectOption('8'); await expect(page.locator('tbody tr').first()).toContainText('8 条'); await shot('clearing-desktop');
  await page.locator('[data-scene="risk"]').click(); await expect(page.locator('label[for="origin"]')).toHaveText('调用应用');
  await page.locator('#template').selectOption('device'); await page.getByRole('tab',{name:'JSON 原文'}).click(); await expect(page.locator('.json-preview')).toContainText('device_age_days');
  await page.getByRole('button',{name:'查看 / 复制'}).click(); await expect(page.locator('dialog[open]')).toBeVisible(); await page.getByRole('button',{name:'复制完整原文'}).click();
  assert.equal(Buffer.byteLength(await page.evaluate(()=>navigator.clipboard.readText())) ,512); await page.getByRole('button',{name:'关闭',exact:true}).click();
  await page.locator('[data-network="delay20"]').click(); await page.locator('#rounds').fill('7'); await expect(page.locator('.summary-metric')).toContainText('1,400');
  assert.equal(await tlsSnapshot(),tls); await shot('risk-desktop');
  await page.locator('[data-scene="payment"]').click(); await expect(page.locator('#origin')).toHaveValue('合成演示企业'); await expect(page.locator('#granularity')).toHaveValue('4');
  const download=page.waitForEvent('download'); await page.getByRole('button',{name:'导出当前100条业务报文'}).click(); assert.equal((await download).suggestedFilename(),'NGCC_100_messages.json');
  await page.evaluate(()=>{window.__financialApiFailure=true;}); await page.getByRole('button',{name:'保存业务样本',exact:true}).click(); await expect(page.locator('.page-error')).toContainText('Dataset API 暂不可用');
  await page.evaluate(()=>{window.__financialApiFailure=false;}); await page.getByRole('button',{name:'保存业务样本',exact:true}).click(); await expect(page.locator('.saved-banner')).toContainText('已保存样本');
  const savedId=await page.evaluate(()=>window.__financialStore.selectedDatasetIds[0]);
  await page.getByRole('button',{name:'新建编辑草稿'}).click(); await page.getByRole('button',{name:'已保存样本',exact:true}).click();
  await page.getByRole('button',{name:'查看 / 使用',exact:true}).click(); await expect(page.locator('.saved-banner')).toBeVisible();
  assert.equal(await page.evaluate(()=>window.__financialStore.selectedDatasetIds[0]),savedId);
  const reads=await page.evaluate(()=>window.__financialCalls.filter(c=>c.url.includes('/datasets/')&&(c.method||'get')==='get')); assert.equal(reads.length,5);
  assert.equal(await tlsSnapshot(),tls);
  await page.getByTestId('pqc-business-next').click(); await expect(page).toHaveURL(`${origin}/pqc/benchmark`); await expect(page.getByTestId('pqc-signature-cards')).toBeVisible();
  assert.equal(await tlsSnapshot(),tls); assert.deepEqual(await page.evaluate(()=>({dataset:window.__financialStore.draft.dataset,rounds:window.__financialStore.repetitions,networks:window.__financialStore.selectedNetworkIds})),{dataset:{source:'existing',dataset_id:savedId},rounds:7,networks:['local','delay20']});
  await page.evaluate(()=>window.__financialRouter.push('/pqc/payment/workbench')); await expect(page.locator('.saved-banner')).toBeVisible();
  for(const width of [1600,1440,1024,768,390]){await page.setViewportSize({width,height:900});await noOverflow();await shot(`saved-${width}`);}
  await page.setViewportSize({width:390,height:844}); await page.getByRole('button',{name:'新建编辑草稿'}).click(); await noOverflow(); await shot('payment-mobile');
  await page.locator('[data-scene="clearing"]').click();await noOverflow();await shot('clearing-mobile');
  await page.locator('[data-scene="risk"]').click();await noOverflow();await shot('risk-mobile');
  await page.getByRole('button',{name:'已保存样本',exact:true}).click(); await expect(page.locator('dialog[open]')).toBeVisible(); await noOverflow(); await shot('datasets-mobile');
  await page.getByRole('button',{name:'删除',exact:true}).click(); await page.getByRole('button',{name:'确认删除',exact:true}).click(); await expect(page.locator('.empty-state')).toBeVisible(); await page.keyboard.press('Escape');
  await page.evaluate(async()=>{await window.__financialCreateDataset('通用旧样本',Array(100).fill('/wA='));});
  await page.getByRole('button',{name:'已保存样本',exact:true}).click();await page.getByRole('button',{name:'查看 / 使用',exact:true}).click();
  await expect(page.locator('.summary-top h2')).toHaveText('历史 / 通用报文');await expect(page.locator('.scene.selected')).toHaveCount(0);await expect(page.locator('.profile-strip')).toContainText('不推断业务结构');
  await expect(page.locator('tbody tr').first()).toContainText('2 B');await page.getByRole('button',{name:'查看原文',exact:true}).first().click();await page.getByRole('button',{name:'复制完整原文'}).click();assert.equal(await page.evaluate(()=>navigator.clipboard.readText()),'/wA=');await page.keyboard.press('Escape');await noOverflow();await shot('unknown-mobile');
  await page.goto(`${origin}/generic-business`);await expect(page.getByTestId('pqc-business-settings')).toBeVisible();await expect(page.getByTestId('financial-business-settings')).toHaveCount(0);await expect(page.getByRole('button',{name:'模拟生成',exact:true})).toBeVisible();
  assert.deepEqual(errors,[]); const result={passed:true,viewports:[1600,1440,1024,768,390],dataset_transport:'synthetic, existing API functions',tls_executions:0,persistent_navigation:true,console_errors:errors}; await writeFile(path.join(output,'result.json'),JSON.stringify(result,null,2)); console.log(JSON.stringify(result));
} finally {await browser?.close();await server.close();}
