import assert from 'node:assert/strict';
import { chromium } from '../runtime/r02-r03-qa/node_modules/playwright/index.mjs';
const browser = await chromium.launch({headless:true});
const page = await browser.newPage({viewport:{width:1440,height:1000}});
const errors=[];page.on('pageerror',e=>errors.push(e.message));
try {
  await page.goto('http://127.0.0.1:18086');
  await page.locator('[name=email]').fill('qa@example.invalid');
  await page.locator('[name=password]').fill('local-ui-test-only-2026');
  await page.getByRole('button',{name:'登录工作台',exact:true}).click();
  await page.locator('.processing-panel').waitFor();
  const seeded=await page.evaluate(async()=>{
    const me=await(await fetch('/api/auth/me')).json();const manager=me.managers[0].id;
    for(let i=1;i<=2;i++){
      const form=new FormData();form.append('file',new File([`无效列,测试编号\n测试,${i}\n`],`需核对-${i}.csv`,{type:'text/csv'}));
      const response=await fetch(`/api/managers/${manager}/documents`,{method:'POST',body:form});if(!response.ok)throw Error(await response.text());
    }
    return manager;
  });
  const panel=page.locator('.processing-panel');
  const entry=panel.getByRole('button',{name:'查看全部 2 份需核对处理结果',exact:true});
  await entry.waitFor({timeout:20000});
  assert.equal(await panel.getAttribute('open'),null);
  const tasksBefore=await page.evaluate(async manager=>(await(await fetch(`/api/managers/${manager}/tasks`)).json()).map(t=>({id:t.id,status:t.status,revision:t.revision})),seeded);
  await entry.click();
  const dialog=page.getByRole('dialog');
  await dialog.getByRole('heading',{name:'后台处理 · 核对清单'}).waitFor();
  await dialog.getByText('需核对-1.csv',{exact:true}).waitFor();
  assert.equal(await dialog.locator('.processing-review-item').count(),2);
  assert.equal(await panel.getAttribute('open'),null);
  await page.screenshot({path:'tmp/processing-reviews-desktop.png',animations:'disabled'});
  await dialog.getByRole('button',{name:/查看与处理 ·/}).first().click();
  await dialog.getByRole('heading',{name:'异常详情',exact:true}).waitFor();
  await dialog.locator('.task-detail').waitFor();
  await page.keyboard.press('Escape');await dialog.waitFor({state:'hidden'});
  await panel.locator('summary').click();
  await panel.getByRole('button',{name:'查看净值解析 2 份需核对处理结果',exact:true}).click();
  await dialog.getByLabel('筛选后台核对类型').waitFor();
  assert.equal(await dialog.getByLabel('筛选后台核对类型').inputValue(),'parse');
  await dialog.getByLabel('筛选后台核对类型').selectOption('extraction');
  await dialog.getByText('当前范围没有需核对结果',{exact:true}).waitFor();
  await dialog.getByLabel('筛选后台核对类型').selectOption('parse');
  await dialog.getByText('需核对-2.csv',{exact:true}).waitFor();
  await page.setViewportSize({width:390,height:844});
  await page.screenshot({path:'tmp/processing-reviews-mobile.png',animations:'disabled'});
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await page.keyboard.press('Escape');await dialog.waitFor({state:'hidden'});
  await entry.focus();await page.keyboard.press('Enter');
  await dialog.getByRole('heading',{name:'后台处理 · 核对清单'}).waitFor();
  assert.equal(await panel.getAttribute('open'),'');
  const tasksAfter=await page.evaluate(async manager=>(await(await fetch(`/api/managers/${manager}/tasks`)).json()).map(t=>({id:t.id,status:t.status,revision:t.revision})),seeded);
  assert.deepEqual(tasksAfter,tasksBefore);
  assert.deepEqual(errors,[]);
  console.log(JSON.stringify({passed:true,checks:['real upload → worker → summary → matching two records','existing task detail opens','click and keyboard do not toggle disclosure','stage filter and empty results','390px layout','opening leaves task ids/status/revisions unchanged']}));
}finally{await browser.close();}
