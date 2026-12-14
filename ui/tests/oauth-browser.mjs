import {chromium} from 'playwright-core';
import {spawnSync} from 'node:child_process';
import assert from 'node:assert/strict';
// Disposable test fixture only. The callback is intercepted, never sent externally.
const [pending,python,db,pairing,redirect]=process.argv.slice(2);
const browser=await chromium.launch({channel:'msedge',headless:true});
try {
  const page=await browser.newPage();
  await page.route(url=>url.origin+url.pathname===redirect,route=>route.fulfill({status:200,contentType:'text/plain',body:'Fixture callback received'}));
  await page.goto(pending);
  await page.getByText(pairing,{exact:true}).waitFor();
  assert.equal(new URL(page.url()).pathname,'/authorize');
  const decision=spawnSync(python,['-m','yakindex.mcp_control','oauth-approve','--db',db,'--code',pairing],{encoding:'utf8',timeout:10000});
  assert.equal(decision.status,0,decision.stderr);
  assert.equal(JSON.parse(decision.stdout).state,'approved');
  // No reload or navigation from the test: the real browser must follow the refresh.
  await page.waitForURL(url=>url.origin+url.pathname===redirect,{timeout:20000});
  const q=new URL(page.url()).searchParams;
  assert.ok(q.get('code'));assert.equal(q.get('state'),'live');
  console.log(JSON.stringify({code:q.get('code'),state:q.get('state')}));
} finally {await browser.close();}
