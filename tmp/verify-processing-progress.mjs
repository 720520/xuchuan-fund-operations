import assert from 'node:assert/strict';
import { chromium } from '../runtime/r02-r03-qa/node_modules/playwright/index.mjs';
const browser = await chromium.launch({headless:true});
const page = await browser.newPage({viewport:{width:1440,height:1000}});
const errors=[];
page.on('pageerror', error=>errors.push(error.message));
const base='http://127.0.0.1:18086';
try {
  await page.goto(base);
  await page.locator('[name=email]').fill('qa@example.invalid');
  await page.locator('[name=password]').fill('local-ui-test-only-2026');
  await page.getByRole('button',{name:'登录工作台',exact:true}).click();
  const panel=page.locator('.processing-panel');
  await panel.getByText('暂无待处理任务',{exact:true}).waitFor();
  const actual=await page.evaluate(async()=>{
    const me=await (await fetch('/api/auth/me')).json();
    return (await fetch(`/api/managers/${me.managers[0].id}/processing-progress`)).json();
  });
  assert.equal(actual.worker.state,'idle');
  let mode='active';
  let requests=0;
  const data={...actual,worker:{state:'running',phase:'valuation',mail:null,updated_at:new Date().toISOString()},stages:[
    {key:'extraction',label:'压缩包解压',pending:0,succeeded:2,review:0,retry_wait:0},
    {key:'valuation',label:'估值导入',pending:4,succeeded:2,review:1,retry_wait:0},
    {key:'position',label:'持仓导入',pending:1,succeeded:0,review:0,retry_wait:1},
    {key:'parse',label:'净值解析',pending:0,succeeded:0,review:0,retry_wait:0},
  ]};
  data.mailboxes.message_errors=1;
  await page.route('**/processing-progress',async route=>{
    requests++;
    if(mode==='error') return route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({detail:'测试网络暂时不可用'})});
    const result=structuredClone(data);
    if(mode==='mail') result.worker={...result.worker,phase:'mail',mail:{processed:3,total:10,failed:1}};
    if(mode==='stale') result.worker={state:'unavailable',phase:null,mail:null,updated_at:null};
    await route.fulfill({contentType:'application/json',body:JSON.stringify(result)});
  });
  await panel.getByText('正在导入估值',{exact:true}).waitFor({timeout:10000});
  assert.equal(await panel.locator('summary [role=progressbar]').getAttribute('aria-valuenow'),'50');
  await panel.getByText('邮件异常 1 项',{exact:true}).waitFor();
  await panel.locator('summary').click();
  await panel.getByText('等待重试 1',{exact:false}).waitFor();
  await page.waitForTimeout(350);
  console.log('desktop geometry', await page.locator('.main-shell').boundingBox(), await panel.boundingBox());
  await page.screenshot({path:'tmp/processing-progress-desktop.png',fullPage:true,animations:'disabled'});
  await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'邮件',exact:true}).click();
  assert.equal(await panel.getAttribute('open'),'');
  mode='mail';
  await panel.getByText('当前文件夹批次已处理 3 / 10 封',{exact:true}).waitFor({timeout:10000});
  assert.equal(await panel.locator('summary [role=progressbar]').getAttribute('aria-valuenow'),'30');
  await page.setViewportSize({width:390,height:844});
  await page.waitForTimeout(350);
  await page.screenshot({path:'tmp/processing-progress-mobile.png',fullPage:true,animations:'disabled'});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true);
  mode='error';
  await panel.getByText('进度刷新失败',{exact:true}).waitFor({timeout:10000});
  assert.equal(await panel.locator('summary [role=progressbar]').count(),0);
  mode='stale';
  await panel.getByText('后台状态未更新',{exact:true}).waitFor({timeout:10000});
  assert.equal(await panel.getByText('进度刷新失败',{exact:true}).count(),0);
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({passed:true,requests,checks:['real API and worker heartbeat','polling progress and counts','review/retry labels','global navigation persists','mail batch progress','390px no overflow','request error and recovery','stale worker warning'],screenshots:['tmp/processing-progress-desktop.png','tmp/processing-progress-mobile.png']}));
} finally { await browser.close(); }
