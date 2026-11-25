import test from 'node:test';
import assert from 'node:assert/strict';
import { positionPresentation, positionEvidence, positionHasNoShares } from '../src/investor-position.ts';
const position = { product_id:'p', share_id:null, current_units:null, current_as_of_date:null, current_source:'unconfirmed', confirmed_units:'100', latest_snapshot_units:'999', difference:null };
test('全部赎回移入无份额，旧持仓不再使其留在有份额列表', () => {
 const exited={...position,current_source:'snapshot',current_units:'314149.28',reviewed_exit:{confirmation_date:'2026-10-16'}};
 assert.equal(positionHasNoShares(exited),true);
 assert.equal(exited.current_units,'314149.28');
 // A later holding supersedes the exit on the API; the investor reappears.
 assert.equal(positionHasNoShares({...exited,reviewed_exit:null,current_units:'0.000001'}),false);
});
test('明确零余额归入无份额，未知及存在差异的余额继续保留待核实', () => {
 const zero={...position,current_source:'snapshot',current_units:'0.000000'};
 assert.equal(positionHasNoShares(zero),true);
 assert.equal(positionHasNoShares({...zero,current_source:'event_balance',difference:'0'}),true);
 assert.equal(positionHasNoShares({...zero,difference:'-12.30'}),false);
 assert.equal(positionHasNoShares({...position,current_units:'0.000000'}),false);
 assert.equal(positionHasNoShares(position),false);
});
test('历史非零份额和部分赎回仍留在有份额中，不因新表未列示而清仓', () => {
 const historical={...position,current_units:'12.50',current_source:'snapshot',current_as_of_date:'2026-10-08'};
 assert.equal(positionHasNoShares(historical),false);
 assert.equal(positionHasNoShares({...historical,current_units:'999999999999999999.000001'}),false);
});
test('没有可靠余额时不将累计变动或旧快照兜底为余额', () => {
 const view=positionPresentation(position);
 assert.equal(view.units,null); assert.equal(view.date,null);assert.equal(view.status,'余额待核实');
 assert.match(view.reconciliation,/不能判定一致/);
});
test('零份额是有效余额；未知差异不等于一致', () => {
 const view=positionPresentation({...position,current_units:'0.000000',current_source:'snapshot',current_as_of_date:'2026-10-26'});
 assert.equal(view.units,'0.000000');assert.equal(view.attention,false);assert.match(view.reconciliation,/不能判定一致/);
 assert.match(positionPresentation({...position,difference:'0.000000'}).reconciliation,/余额一致/);
 assert.match(positionPresentation({...position,difference:'2.123456'}).reconciliation,/2.123456/);
});
test('旧日期余额不冒充产品最新持仓', () => {
 const view=positionPresentation({...position,current_units:'12',current_source:'snapshot',current_as_of_date:'2026-10-08'},'2026-10-26');
 assert.equal(view.units,'12');assert.equal(view.status,'历史余额 · 待核实');assert.equal(view.attention,true);
});
test('已核实全部赎回展示零份额与确认日期，不再提示历史余额待核实', () => {
 const row={...position,current_units:'314149.28',latest_snapshot_units:'314149.28',snapshot_as_of_date:'2026-10-15',current_source:'snapshot',current_as_of_date:'2026-10-15',reviewed_exit:{change_id:'r',confirmation_date:'2026-10-16',document_ids:['confirmation'],mail_item_ids:[],matter_ids:['trade']}};
 const view=positionPresentation(row,'2026-11-10');
 assert.equal(view.units,'0.000000');assert.equal(view.date,'2026-10-16');
 assert.equal(view.status,'已确认全部赎回');assert.equal(view.attention,false);
 assert.match(view.reconciliation,/314149.28/);assert.equal(row.current_units,'314149.28');
});
test('证据排除待确认、作废和已被替代的事件，并按实际业务日期排序', () => {
 const event=(id,status,effective_date,extra={})=>({id,status,effective_date,created_at:'2026-01-01',product_id:'p',share_id:null,...extra});
 const ledger={events:[event('a','confirmed','2026-10-26'),event('b','pending','2026-10-27',{supersedes_event_id:'a'}),event('c','void','2026-10-28'),event('d','confirmed',null,{confirmation_date:'2026-10-25'}),event('e','confirmed','2026-10-24')],snapshots:[{id:'s',product_id:'p',share_id:null}]};
 assert.equal(positionEvidence(ledger,position).event.id,'d');assert.equal(positionEvidence(ledger,position).snapshot.id,'s');
});

test('同日明细精确合计，排除历史和未知记录，保留实际差额', async () => {
 const {productPositionComparison}=await import('../src/investor-position.ts');
 const row=(investorId,units,date='2026-10-26',share_id='B')=>({investorId,position:{...position,share_id,current_units:units,current_as_of_date:date,current_source:'snapshot'}});
 const total={valuation_date:'2026-10-26',total_shares:'0.300001'};
 const result=productPositionComparison([row('a','0.1'),row('b','0.2'),row('c','9','2026-10-08'),row('d',null)],total);
 assert.equal(result.sum,'0.300000');assert.equal(result.difference,'-0.000001');assert.equal(result.omitted,2);assert.equal(result.matches,false);
 assert.equal(productPositionComparison([row('a','0.300001')],total).matches,true);
 assert.equal(productPositionComparison([row('a','1','2026-10-26',null),row('a','1')],total),null);
 assert.equal(productPositionComparison([row('a','1','2026-10-08')],total),null);
});
test('同日合计使用赎回核对结论，不将旧快照余额再次计入', async () => {
 const {productPositionComparison}=await import('../src/investor-position.ts');
 const rows=[{investorId:'a',position:{...position,current_source:'snapshot',current_units:'100',current_as_of_date:'2026-10-15',reviewed_exit:{confirmation_date:'2026-10-16'}}}];
 assert.equal(productPositionComparison(rows,{valuation_date:'2026-10-15',total_shares:'100'}),null);
 assert.equal(productPositionComparison(rows,{valuation_date:'2026-10-16',total_shares:'0'}).sum,'0.000000');
});
