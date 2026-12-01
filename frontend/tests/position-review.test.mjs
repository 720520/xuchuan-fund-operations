import test from 'node:test';
import assert from 'node:assert/strict';
import { shareAmount, initialReview, mergeRecognition, completionReady, factSummary, reviewConfirmationDate } from '../src/position-review.ts';
const change = { change_kind:'balance', before:{date:'2026-10-23',units:'100.000000'}, after:{date:'2026-10-26',units:'80.000000'}, delta:'-20.000000', business_type:null,confirmation_date:null,missing_reason:null,notes:'',review_reason:null,documents:[] };
const recognized = {...change, documents:[{recognized:[{business_type:'redemption',confirmation_date:'2026-10-26'}]}]};
test('无确认依据不根据份额方向预填交易；保持十进制精度', () => {
 assert.equal(initialReview(change).kind, '');
 assert.equal(shareAmount('999999999999999999.123456'),'999,999,999,999,999,999.123456');
 assert.equal(shareAmount('422225.980000'),'422,225.98');
});
test('新关联确认单只补未手动修改字段，移除依据撤销未核实的预填', () => {
 const draft = {...initialReview(change), notes:'保留手写结论',kind:'multiple'};
 assert.deepEqual(mergeRecognition(draft,{kind:true,notes:true},recognized),{...draft,day:'2026-10-26'});
 assert.equal(mergeRecognition(initialReview(recognized),{},change).kind,'');
 const multiple={...recognized, documents:[...recognized.documents,...recognized.documents]};
 assert.equal(initialReview(multiple).kind,'');
});
test('缺失记录保留事实摘要，结论选填，非交易不提交预填日期', () => {
 const missing={...change,change_kind:'missing',review_reason:'missing_from_statement',after:{date:'2026-10-26',units:null},delta:null};
 assert.match(factSummary(missing), /当前余额及变化份额待核实/);
 assert.equal(initialReview(missing).notes,'');
 const form={...initialReview(missing),reason:'omitted',notes:'托管已核实漏列'};
 assert.equal(completionReady(missing,form),false);
 const withEvidence={...missing,documents:[{document_id:"doc",recognized:[]}]};
 assert.equal(completionReady(withEvidence,form),true);
 assert.equal(completionReady(withEvidence,{...form,notes:''}),true);
 assert.equal(completionReady(withEvidence,{...form,reason:'redeemed'}),false);
 assert.equal(completionReady(withEvidence,{...form,reason:'redeemed',kind:'redemption',day:'2026-10-26',documentId:'doc',units:'100',amount:'125'}),true);
});

test('未列示事项不将持仓日期当作确认日期，已保存或识别日期优先', () => {
 const missing={...change,change_kind:'missing',before:{date:'2026-11-05',units:'236367.500000'},after:{date:'2026-11-06',units:null},delta:null};
 assert.equal(initialReview(missing).day,'');
 assert.equal(initialReview(change).day,'');
 assert.equal(initialReview({...missing,confirmation_date:'2026-11-06'}).day,'2026-11-06');
 const fromSlip={...missing,documents:[{recognized:[{business_type:'redemption',confirmation_date:'2026-11-06'}]}]};
 assert.equal(initialReview(fromSlip).day,'2026-11-06');
 assert.equal(mergeRecognition({...initialReview(missing),day:'2026-11-05'},{day:true},fromSlip).day,'2026-11-05');
 const noTrade={...initialReview(missing),reason:'omitted'};
 assert.equal(reviewConfirmationDate(missing,noTrade),null);
 assert.equal(completionReady({...missing,documents:[{recognized:[]}]},noTrade),true);
 assert.equal(reviewConfirmationDate(missing,{...noTrade,kind:'redemption',reason:'redeemed'}),null);
});

 test('申赎必须根据确认单填写份额金额，零金额允许，不用持仓差额补填', () => {
 const evidence={...change, documents:[{document_id:'doc',recognized:[]}]};
 const form={...initialReview(evidence),kind:'redemption',day:'2026-10-26'};
 assert.equal(form.units,'');assert.equal(form.amount,'');
 assert.equal(completionReady(evidence,form),false);
 assert.equal(completionReady(evidence,{...form,units:'20',amount:'0'}),true);
 assert.equal(completionReady(evidence,{...form,units:'20',amount:'-1'}),false);
 });

test('恢复多份依据中的已选确认单，只带入所选单据的日期和数值', () => {
 const first={document_id:'one',recognized:[{business_type:'redemption',confirmation_date:'2026-10-24',units:'7',amount:'8'}]};
 const second={document_id:'two',recognized:[{business_type:'redemption',confirmation_date:'2026-10-25',units:'13',amount:'15'}]};
 const form=initialReview({...change,documents:[first,second],transaction_details:{document_id:'two'}});
 assert.equal(form.day,'2026-10-25');assert.equal(form.units,'13');assert.equal(form.amount,'15');
});

test('已办结的全部赎回摘要不再提示余额待核实', () => {
 const saved={...change,change_kind:'missing',status:'completed',business_type:'redemption',missing_reason:'redeemed',confirmation_date:'2026-10-24'};
 assert.match(factSummary(saved),/已核实全部赎回/);assert.doesNotMatch(factSummary(saved),/待核实/);
});

test('表格确认函自动带入本笔交易份额、金额、日期及TA编号，保留人工编辑', () => {
 const parsed={...change,documents:[{document_id:'pdf',recognized:[{business_type:'purchase',confirmation_date:'2026-11-05',units:'117068.60',amount:'100000.00',business_ref:'202611050000123456'}]}]};
 const form=initialReview(parsed);
 assert.equal(form.documentId,'pdf');assert.equal(form.kind,'purchase');assert.equal(form.day,'2026-11-05');
 assert.equal(form.units,'117068.60');assert.equal(form.amount,'100000.00');assert.equal(form.businessRef,'202611050000123456');
 const merged=mergeRecognition({...initialReview(change),amount:'99999.00'}, {amount:true}, parsed);
 assert.equal(merged.units,'117068.60');assert.equal(merged.amount,'99999.00');
});
