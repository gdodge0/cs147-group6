import {test,expect} from '@playwright/test';
test('polls, preserves data on failure, recovers and clears data on expiry',async({page})=>{
 let calls=0,mode='ok';
 await page.route('**/api/session',r=>r.fulfill({json:{email:'gdodge@uci.edu',admin:true,csrf:'test'}}));
 await page.route('**/api/v1/dashboard?*',r=>{calls++;return r.fulfill({status:mode==='error'?500:mode==='expired'?401:200,json:{temp:74.2,ts:Date.now()/1000,humidity:0,humidity_ts:Date.now()/1000-60,points:[]}})});
 await page.goto('/');await expect(page.locator('[data-metric=temp] .reading')).toContainText('74.2');
 await expect(page.locator('[data-metric=humidity] .reading')).toContainText('0.0');
 await expect(page.locator('[data-metric=humidity]')).toContainText('Stale');
 await expect.poll(()=>calls,{timeout:5000}).toBeGreaterThan(1);
 mode='error';await expect(page.getByRole('alert')).toHaveText('Unable to update.');await expect(page.locator('[data-metric=temp] .reading')).toContainText('74.2');
 mode='ok';await expect(page.getByRole('alert')).toHaveCount(0);
 mode='expired';await expect(page.getByRole('link',{name:'Sign in with UCI'})).toBeVisible();await expect(page.locator('.reading')).toHaveCount(0);
});
test('custom range and mobile layout',async({page})=>{
 await page.setViewportSize({width:390,height:844});
 await page.route('**/api/session',r=>r.fulfill({json:{email:'member@uci.edu',admin:false,csrf:'test'}}));
 await page.route('**/api/v1/dashboard?*',r=>r.fulfill({json:{temp:null,points:[]}}));
 await page.goto('/');await expect(page.getByRole('button',{name:'Users',exact:true})).toHaveCount(0);
 await page.getByLabel('Range').selectOption('custom');await page.getByLabel('From').fill('2026-11-01T00:00');await page.getByLabel('To',{exact:true}).fill('2026-11-02T00:00');
 await expect(page.getByRole('alert')).toHaveCount(0);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy();
});
