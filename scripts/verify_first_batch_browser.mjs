import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { chromium } from '../runtime/r02-r03-qa/node_modules/playwright/index.mjs';

const base = process.env.FIRST_BATCH_BASE;
const data = JSON.parse(process.env.FIRST_BATCH_FIXTURE);
assert.match(base, /^http:\/\/127\.0\.0\.1:\d+$/);
const browser = await chromium.launch({headless: true});
const report = {date: new Date().toISOString(), browser: await browser.version(), checks: [], errors: []};
async function eventually(check, message) {
  const end = Date.now() + 15000;
  while (Date.now() < end) {
    try { if (await check()) return; } catch { }
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  throw new Error(message);
}
async function login(name) {
  const context = await browser.newContext({viewport: {width: 1440, height: 1000}});
  const page = await context.newPage();
  page.on('pageerror', error => report.errors.push(error.message));
  await page.goto(base);
  await page.locator('[name=email]').fill(`${name}@test.invalid`);
  await page.locator('[name=password]').fill(data.password);
  await page.getByRole('button', {name: '登录工作台', exact:true}).click();
  await page.getByRole('button', {name:'业务',exact:true}).waitFor();
  await page.getByRole('button', {name:'业务',exact:true}).click();
  await page.getByLabel('搜索申赎记录', {exact:true}).waitFor();
  return {context, page};
}
let a, b;
try {
  a = await login('ops'); b = await login('colleague');
  const page = a.page;
  const list = page.locator('.business-matter-list');
  await eventually(async () => await list.locator('.business-matter-cards > button').count() === 50, 'first business page must contain 50 records');
  assert.match(await list.innerText(), /共 120 笔/);
  const heading = await page.locator('.business-matter-heading').innerText();
  await list.getByRole('button', {name:'下一页',exact:true}).click();
  await eventually(async () => (await list.innerText()).includes('第 2 页'), 'business second page');
  assert.equal(await page.locator('.business-matter-heading').innerText(), heading);
  await list.getByRole('button', {name:'下一页',exact:true}).click();
  await eventually(async () => await list.locator('.business-matter-cards > button').count() === 20, 'business tail page');
  report.checks.push('120 business records / 50 per page / pinned detail across pages');

  // A delayed previous keyword must not replace the latest search result.
  await page.route('**/business-matters?*', async route => {
    if (new URL(route.request().url()).searchParams.get('q') === 'R02-REF-0000') {
      await new Promise(resolve => setTimeout(resolve, 800));
    }
    try { await route.continue(); } catch { }
  });
  const search = page.getByLabel('搜索申赎记录', {exact:true});
  const oldRequest = page.waitForRequest(request => request.url().includes('q=R02-REF-0000'));
  await search.fill('R02-REF-0000'); await oldRequest;
  await search.fill('R02-REF-0118');
  await eventually(async () => await list.locator('.business-matter-cards > button').count() === 1 && (await list.innerText()).includes('R02-REF-0118'), 'latest search');
  await new Promise(resolve => setTimeout(resolve, 950));
  assert.match(await list.innerText(), /R02-REF-0118/);
  await list.locator('.business-matter-cards > button').click();
  await page.locator('.business-matter-heading').getByText(/R02-REF-0118/).waitFor();
  report.checks.push('300ms debounced search / stale response protection / old record detail');

  const detail = page.locator('.business-matter-detail');
  await detail.locator('summary').filter({hasText:'已有资料'}).click();
  await detail.getByRole('button', {name:'搜索资料原件',exact:true}).click();
  await detail.getByLabel('搜索资料原件', {exact:true}).fill('R02-file-0000');
  await detail.getByRole('button', {name:'R02-file-0000.txt',exact:true}).click();
  const documentForm = detail.locator('form').filter({has: page.locator('select[name=document_id]')});
  await documentForm.getByRole('button', {name:'关联',exact:true}).click();
  await detail.getByText('资料已关联。', {exact:true}).waitFor();
  await detail.getByRole('button', {name:'搜索归档邮件',exact:true}).click();
  await detail.getByLabel('搜索归档邮件', {exact:true}).fill('R02-message-0000');
  await detail.getByRole('button', {name:/^R02-message-0000 ·/}).click();
  const mailForm = detail.locator('form').filter({has: page.locator('select[name=mail_item_id]')});
  await mailForm.getByRole('button', {name:'关联',exact:true}).click();
  await detail.getByText('邮件已关联。', {exact:true}).waitFor();
  report.checks.push('search and associate document beyond 300 and mail beyond 500');

  await detail.getByRole('button', {name:'编辑记录',exact:true}).click();
  await page.getByText('备注与差异说明（选填）',{exact:true}).click();
  await page.locator('[name=notes]').fill('未保存的编辑保持');
  const refreshRequest = page.waitForRequest(request => request.url().includes('/business-matters?'), {timeout:20000});
  await refreshRequest;
  assert.equal(await page.locator('[name=notes]').inputValue(), '未保存的编辑保持');
  await page.keyboard.press('Escape');
  report.checks.push('15-second background refresh preserves unsaved edit');

  await page.getByRole('button', {name:'邮件',exact:true}).click();
  await page.locator('.mail-routing-panel > summary').click();
  const routing = page.locator('.mail-routing-panel');
  await routing.getByLabel('附件分流状态', {exact:true}).selectOption('all');
  await eventually(async () => await routing.locator('article').count() === 200, '200 route first page');
  await routing.getByRole('button', {name:'全选本页',exact:true}).click();
  await routing.getByRole('button', {name:'下一页附件',exact:true}).click();
  await eventually(async () => await routing.locator('article').count() > 0 && await routing.locator('article').count() < 200, 'route tail');
  assert.equal(await routing.locator('input[type=checkbox]:checked').count(), 0);
  await routing.getByLabel('搜索附件分流',{exact:true}).fill('R02-attachment-0000');
  await eventually(async () => await routing.locator('article').count() === 1, 'find tail attachment');
  const route = routing.locator('article');
  const label = '附件 R02-attachment-0000.txt 的业务事项';
  await route.getByRole('button',{name:`搜索${label}`,exact:true}).click();
  await route.getByLabel(`搜索${label}`,{exact:true}).fill('R02-REF-0118');
  await route.getByRole('button',{name:/R02-REF-0118/}).click();
  // The second operator changes the chosen matter after the first has selected
  // it. A 409 must refresh the chosen revision without losing the chosen ID.
  await b.page.getByLabel('搜索申赎记录',{exact:true}).fill('R02-REF-0118');
  await eventually(async () => await b.page.locator('.business-matter-cards > button').count() === 1, 'second operator search');
  await b.page.locator('.business-matter-cards > button').click();
  await b.page.locator('.business-matter-heading').getByText(/R02-REF-0118/).waitFor();
  await b.page.getByRole('button',{name:'编辑记录',exact:true}).click();
  await b.page.getByText('备注与差异说明（选填）',{exact:true}).click();
  await b.page.locator('[name=notes]').fill('第二个账号核对记录');
  await b.page.getByRole('button',{name:'保存变更',exact:true}).click();
  await eventually(async () => await b.page.locator('[name=notes]').count() === 0, 'second operator saved');
  await route.getByLabel('选择附件 R02-attachment-0000.txt',{exact:true}).check();
  const staleConfirm = page.waitForResponse(response => response.url().endsWith('/mail-attachment-routes/confirm-batch'));
  await routing.getByRole('button',{name:'确认所选 1',exact:true}).click();
  assert.equal((await staleConfirm).status(),409);
  await routing.getByText('业务事项已被其他人更新，请刷新后重试',{exact:true}).waitFor();
  await routing.getByRole('button',{name:'刷新',exact:true}).click();
  await route.getByLabel('选择附件 R02-attachment-0000.txt',{exact:true}).check();
  await routing.getByRole('button',{name:'确认所选 1',exact:true}).click();
  await routing.getByText('已确认 1 个附件；业务状态未自动推进。',{exact:true}).waitFor();
  report.checks.push('220+ routes / current-page selection cleared / remote choice / concurrent change conflict and refresh recovery');

  // Both accounts hold the same displayed revision before one requeues the job.
  for (const who of [a,b]) {
    await who.page.getByRole('button',{name:'业务',exact:true}).click();
    await who.page.getByText('投资者信息与份额',{exact:true}).click();
    await who.page.getByText('持仓附件导入记录',{exact:true}).click();
    await who.page.getByRole('button',{name:'查看导入结果',exact:true}).click();
    await who.page.getByRole('button',{name:'问题已处理，重新排队',exact:true}).waitFor();
  }
  const firstRetry = a.page.waitForResponse(response => response.url().endsWith(`/position-import-jobs/${data.jobId}/retry`));
  await a.page.getByRole('button',{name:'问题已处理，重新排队',exact:true}).click();
  assert.equal((await firstRetry).status(), 200);
  const staleRetry = b.page.waitForResponse(response => response.url().endsWith(`/position-import-jobs/${data.jobId}/retry`));
  await b.page.getByRole('button',{name:'问题已处理，重新排队',exact:true}).click();
  assert.equal((await staleRetry).status(), 409);
  await b.page.getByText('任务已变化，请刷新后重试',{exact:true}).waitFor();
  await a.page.locator('.position-import-panel').screenshot({path:`${data.output}/account-a.png`});
  await b.page.locator('.position-import-panel').screenshot({path:`${data.output}/account-b-conflict.png`});
  report.checks.push('two authenticated browser contexts / one retry accepted / stale revision rejected');
  assert.deepEqual(report.errors, []);
  report.passed = true;
} catch(error) {
  report.passed = false; report.failure = error.stack;
  if(a) await a.page.locator('.position-import-panel').screenshot({path:`${data.output}/failure.png`,fullPage:true});
  throw error;
} finally {
  await writeFile(`${data.output}/report.json`, JSON.stringify(report,null,2));
  await browser.close();
}
