const {test,expect}=require('@playwright/test');
const group={order_id:'PAPER-SPREAD-TEST',strategy:'BEAR_CALL_CREDIT',underlying:'NIFTY',expiry:'2026-12-29',quantity:65,credit:650,reserved_loss:2700,legs:[{symbol:'NFO:TESTA',side:'SELL',price:20},{symbol:'NFO:TESTB',side:'BUY',price:10}],status:'OPEN',entry_time:'2026-12-23T11:00:00+05:30'};
async function setup(page){
  let calls=0, stale=false, fail=false, closed=false;
  await page.route('**/api/**',async route=>{
    const path=new URL(route.request().url()).pathname;
    if(path==='/api/broker/paper/status'){
      if(stale)return route.fulfill({status:503,json:{error:'unavailable'}});
      return route.fulfill({json:{connected_paper:true,entry_enabled:false,connected:true,persistence_ready:true,halted:false,open_positions:[],closed_positions:[],open_spreads:closed?[]:[group],closed_spreads:closed?[{...group,status:'CLOSED',gross:-130,cost:90,net:-220,exit_prices:[21,9],exit_reason:'MANUAL_EXIT'}]:[],daily_pnl:closed?-130:0,trade_count:1,max_daily_loss:-5000}});
    }
    if(path==='/api/broker/exit'){
      calls++;
      expect(route.request().postDataJSON()).toEqual({order_id:group.order_id});
      await new Promise(r=>setTimeout(r,300));
      if(fail)return route.fulfill({status:409,json:{error:'Fresh two-leg exit evidence unavailable'}});
      closed=true;
      return route.fulfill({json:{action:'executed'}});
    }
    return route.fulfill({status:403,json:{error:'Unexpected API blocked by test'}});
  });
  await page.goto('/paper');
  await expect(page.getByRole('button',{name:'Exit both legs'})).toBeEnabled();
  return {calls:()=>calls,stale:()=>stale=true,fail:()=>fail=true};
}
test('cancel retains both legs',async({page})=>{
  const s=await setup(page);
  page.once('dialog',d=>d.dismiss());
  await page.getByRole('button',{name:'Exit both legs'}).click();
  expect(s.calls()).toBe(0);
  await expect(page.getByText('NFO:TESTA',{exact:false})).toBeVisible();
});
test('confirmed exit sends one group request and displays net history',async({page})=>{
  const s=await setup(page);
  page.once('dialog',d=>d.accept());
  await page.getByRole('button',{name:'Exit both legs'}).click();
  await expect(page.getByRole('button',{name:'Exit both legs'})).toBeDisabled();
  await expect(page.getByRole('button',{name:'Exit both legs'})).toHaveCount(0);
  expect(s.calls()).toBe(1);
  await expect(page.getByText('Net ₹-220.00',{exact:false})).toBeVisible();
});
test('rejected exit retains group',async({page})=>{
  const s=await setup(page);s.fail();
  page.once('dialog',d=>d.accept());
  await page.getByRole('button',{name:'Exit both legs'}).click();
  await expect(page.getByText('Fresh two-leg exit evidence unavailable',{exact:false})).toBeVisible();
  await expect(page.getByRole('button',{name:'Exit both legs'})).toBeEnabled();
  expect(s.calls()).toBe(1);
});
test('stale status disables exit',async({page})=>{
  const s=await setup(page);s.stale();
  await expect(page.getByRole('button',{name:'Exit both legs'})).toBeDisabled({timeout:10000});
  expect(s.calls()).toBe(0);
});
