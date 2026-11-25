import assert from 'node:assert/strict';
import {chromium} from '../runtime/r02-r03-qa/node_modules/playwright/index.mjs';
const browser=await chromium.launch({headless:true});
const page=await browser.newPage({viewport:{width:1440,height:1000}});
let calls=0,fail=false;const errors=[];page.on('pageerror',e=>errors.push(e.message));
try {
await page.route('**/processing-progress',async route=>{calls++;if(fail)await route.fulfill({status:503,contentType:'application/json',body:JSON.stringify({detail:'测试请求失败'})});else await route.continue();});
await page.goto('http://127.0.0.1:18086');await page.locator('[name=email]').fill('qa@example.invalid');await page.locator('[name=password]').fill('local-ui-test-only-2026');await page.getByRole('button',{name:'登录工作台',exact:true}).click();
const panel=page.locator('.processing-panel');const refresh=panel.getByRole('button',{name:'刷新进度',exact:true});
await refresh.waitFor();await page.waitForFunction(()=>!document.querySelector('.processing-refresh').disabled);
assert.equal(calls,1);
await page.waitForTimeout(17000);assert.equal(calls,1,'no polling despite ordinary application refresh');
await page.evaluate(()=>document.dispatchEvent(new Event('visibilitychange')));await page.waitForTimeout(500);assert.equal(calls,1,'visibility changes do not refresh');
await refresh.click();await page.waitForFunction(()=>!document.querySelector('.processing-refresh').disabled);assert.equal(calls,2);assert.equal(await panel.getAttribute('open'),null);
fail=true;await refresh.click();await panel.getByText('进度刷新失败',{exact:true}).waitFor();assert.equal(calls,3);
await page.waitForTimeout(4500);assert.equal(calls,3,'no automatic retry');
fail=false;await refresh.focus();await page.keyboard.press('Enter');await page.waitForFunction(()=>!document.querySelector('.processing-refresh').disabled);assert.equal(calls,4);assert.equal(await panel.getAttribute('open'),null);
await panel.locator('summary').click();await panel.getByText(/手动刷新。/).waitFor();
await page.setViewportSize({width:390,height:844});await page.screenshot({path:'tmp/progress-manual-mobile.png',animations:'disabled'});
assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);assert.deepEqual(errors,[]);
console.log(JSON.stringify({passed:true,calls,checks:['one initial request','no 4s polling or 15s parent refresh requests','no visibility refresh','manual click/keyboard refresh','manual error retry','button does not toggle disclosure','mobile layout']}));
}finally{await browser.close();}
