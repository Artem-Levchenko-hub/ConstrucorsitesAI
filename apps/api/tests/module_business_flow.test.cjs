// Run against an explicitly supplied disposable PostgreSQL database.
const assert=require("node:assert/strict");
const {test}=require("node:test");
const {randomUUID}=require("node:crypto");
const path=require("node:path");
const fs=require("node:fs");
const root=path.resolve(__dirname,"../src/yleum_api/templates/max-modular/v1");
const modules=process.env.QA_MAX_MODULE_NODE_MODULES;
const connectionString=process.env.QA_MAX_MODULE_TEST_DATABASE_URL;
const read=file=>fs.readFileSync(path.join(root,file),"utf8");
const form=values=>{const f=new FormData();for(const [k,v] of Object.entries(values))f.set(k,v);return f};
test("isolated roles, invitations, scoped analytics, refunds and consent", {skip:!modules||!connectionString},async t=>{
  const ts=require(path.join(modules,"typescript"));
  const {Pool}=require(path.join(modules,"pg"));
  const schema="business_"+randomUUID().replaceAll("-","");
  const pool=new Pool({connectionString,options:"-c search_path="+schema+",public"});
  const admin={id:"13",role:"admin"},customer={id:"21",role:"customer"},staff={id:"21",role:"staff"};
  const installed=["cart","orders","payments","reminders"];
  const deps={
    "node:crypto":require("node:crypto"),zod:require(path.join(modules,"zod")),
    "@/lib/db":{pool},"./actor":{requireModuleAdmin:async()=>admin,resolveModuleActor:async()=>customer},
    "next/cache":{revalidatePath(){}}, "next/navigation":{redirect:where=>{throw Error(where)}},
    "./navigation":{sectionHref:(_,q)=>q.team},"@/lib/omnia/management-resources":{ManagementError:Error},
    "./composition.json":{install_order:installed},
    "@/lib/modular/composition.json":{install_order:installed,composition:{integrations:["yookassa","max-notifications"]}},
  };
  function load(file){
    const exports={};
    const output=ts.transpileModule(read(file+".ts"),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,esModuleInterop:true}}).outputText;
    new Function("exports","require",output)(exports,key=>deps[key]);
    return exports;
  }
  const store=name=>load("modules/"+name+"/src/lib/modular/"+name+"/store");
  const access=deps["./access"]=deps["@/lib/modular/access"]=load("common/src/lib/modular/access");
  deps["./business-trial"]=deps["@/lib/modular/business-trial"]=load("common/src/lib/modular/business-trial");
  const tx=deps["./transaction"]=deps["@/lib/modular/transaction"]=load("common/src/lib/modular/transaction");
  const team=load("common/src/lib/modular/team-actions");
  const stats=store("analytics"),notices=store("reminders");
  const integration=deps["./integration-rpc"]=load("integrations/transactions/src/lib/modular/integration-rpc");
  const {handleRefundSync}=load("integrations/transactions/src/lib/modular/refund-rpc");
  const query=(...args)=>pool.query(...args).then(r=>r.rows);
  await query("create schema "+schema);
  try{
    const dirs=["common","integrations/transactions",...fs.readdirSync(path.join(root,"modules")).map(name=>"modules/"+name)];
    const sql=dirs.filter(dir=>fs.existsSync(path.join(root,dir,"drizzle"))).flatMap(dir=>fs.readdirSync(path.join(root,dir,"drizzle")).filter(n=>n.endsWith(".sql")).map(n=>[n,dir]));
    for(const [name,dir] of sql.sort())await query(read(dir+"/drizzle/"+name));
    await query("insert into module_team(max_user_id,role) values('13','admin')");
    await t.test("one applicant, explicit approval, expiry, scoped grants and revocation",async()=>{
      const issue=()=>team.invite({message:""},form({label:"Анна",bot:"example_bot"}));
      const invite=await issue();
      assert.ok(invite.link.endsWith("team_"+invite.token));
      const apply=()=>team.applyInvite("",form({token:invite.token}));
      const replies=await Promise.all([apply(),apply()]);
      assert.equal(replies.filter(x=>x.startsWith("Заявка отправлена")).length,1);
      const [row]=await query("select * from module_team_invites");
      assert.notEqual(row.digest,invite.token);
      assert.equal(await access.staffCanWrite(pool,staff,"orders"),false);
      const approve=()=>team.decideInvite(form({invite:row.id,applicant:row.applicant,decision:"approve"}));
      await assert.rejects(approve(),/joined/);
      await assert.rejects(approve(),/stale/);
      assert.equal(await access.staffCanWrite(pool,staff,"payments"),false);
      const [m]=await query("select granted_at::text from module_team where max_user_id='21'");
      await assert.rejects(team.saveLimits(form({user:"21",membership:m.granted_at,previous:Object.keys(access.areas).sort().join(","),orders:"yes"})),/updated/);
      assert.equal(await access.staffCanWrite(pool,staff,"orders"),true);
      assert.equal(await access.staffCanWrite(pool,staff,"payments"),false);
      await query("delete from module_team where max_user_id='21'");
      assert.equal(await access.staffCanWrite(pool,staff,"orders"),false);
      const expired=await issue();
      await query("update module_team_invites set expires_at=now()-interval '1 minute'");
      assert.match(await team.applyInvite("",form({token:expired.token})),/Код не подходит/);
      assert.ok((await query("select * from module_team_log")).length>=4);
    });
    const id=randomUUID(),intent=randomUUID();
    await query("insert into module_orders(id,customer_id,checkout_id,total_minor,created_at) values($1,'21',gen_random_uuid(),50000,'2026-03-01 21:00Z')",[id]);
    await query("insert into module_order_fulfillment(order_id,assignee) values($1,'13')",[id]);
    await t.test("stale receipt rejected, idempotent refund, separate Moscow days and role filters",async()=>{
      const ledger=store("payments"),sources={hasOrders:true,hasPayments:true};
      assert.equal(await ledger.recordPayment(admin,sources,form({subject:id,kind:"order",method:"cash",amount:"49999"})),"unavailable");
      await query("insert into module_payments values('order',$1,'21',50000,'online','21','2026-03-01 21:00Z')",[id]);
      await query("insert into module_online_payments(id,kind,subject_id,customer_id,amount_minor,state) values($1,'order',$2,'21',50000,'succeeded')",[intent,id]);
      const payload={op:"module-refund-sync",actor:"21",intent,total:50000,refunds:[{id:"refund-test-00001",amount:14000,created:"2026-03-02T21:00:00Z"}]};
      for(const field of [{actor:"22"},{total:10},{refunds:[...payload.refunds,...payload.refunds]}])
        await assert.rejects(handleRefundSync({...payload,...field}));
      await Promise.all([handleRefundSync(payload),handleRefundSync(payload)]);
      const [paid]=await ledger.listPayments(customer,sources,"paid",true);
      assert.equal(paid.refunded,"14000");
      assert.equal((await ledger.listPayments(customer,sources,"unpaid",true)).length,0);
      const metrics=(user,date,member)=>stats.collectModuleMetrics(user,sources,{from:date,to:date,member});
      assert.equal((await metrics(admin,"2026-03-02","13")).payments.received,"50000");
      assert.equal((await metrics(admin,"2026-03-02","11")).orders.ordered,"0");
      assert.equal((await metrics(customer,"2026-03-03")).payments.returned,"14000");
      assert.equal((await metrics({...customer,id:"22"},"2026-03-03")).payments.returned,"0");
      assert.deepEqual(stats.periodsFor(7,"2024-03-01","2024-03-01").previous,{from:"2024-02-29",to:"2024-02-29"});
    });
    await t.test("opt-in, single dispatch, confirmed refusals only and opt-out",async()=>{
      await query("insert into module_reminder_settings(enabled) values(true)");
      await query("update module_orders set status='ready' where id=$1",[id]);
      const queue=()=>tx.queueStatus(pool,installed,id,"ready");
      const claim=()=>notices.claimDueReminder(randomUUID());
      await notices.saveReminderPreference(customer,true);
      await queue();assert.equal(await claim(),null);
      await notices.saveReminderPreference(customer,true,true);
      await queue();
      const claims=(await Promise.all([claim(),claim()])).filter(Boolean);
      assert.equal(claims.length,1);
      const first=claims[0];
      assert.equal(first.kind,"ready");
      await notices.failed(first.id,"token");
      assert.equal(await notices.retryReminder(staff,first.id),false);
      assert.equal(await notices.retryReminder(admin,first.id),true);
      const second=await claim();
      await notices.failed(second.id,"unknown");
      assert.equal(await notices.retryReminder(admin,second.id),false);
      await queue();
      await notices.saveReminderPreference(customer,false);
      assert.equal(await claim(),null);
    });
    await t.test("bind checkout to the shown amount and reconcile only a matching online intent",async()=>{
      const subject=randomUUID(),item=randomUUID();
      await query("insert into module_catalog_items(id,name,price_minor,in_stock) values($1,'Чай',25000,2)",[item]);
      await query("insert into module_orders(id,customer_id,checkout_id,total_minor) values($1,'21',gen_random_uuid(),25000)",[subject]);
      await query("insert into module_order_items values($1,$2,'Чай',1,25000)",[subject,item]);
      const reserve=extra=>integration.handleModuleIntegration({
        op:"module-payment-reserve",actor:"21",kind:"order",subject,expected_amount:"25000",pending_intent:null,...extra
      });
      await assert.rejects(reserve({expected_amount:"24000"}));
      await assert.rejects(reserve({expected_amount:undefined}));
      const claim=await (await reserve({})).json();
      await assert.rejects(reserve({}));
      assert.equal((await (await reserve({pending_intent:claim.id})).json()).id,claim.id);
      const sync=(state,extra={})=>handleRefundSync({
        op:"module-refund-sync",actor:"21",intent:claim.id,total:25000,refunds:[],
        settlement:{state,purchase:{kind:"order",subject},captured:null},...extra
      });
      await assert.rejects(sync("succeeded",{actor:"22"}));
      await assert.rejects(sync("succeeded",{total:24000}));
      await assert.rejects(sync("succeeded",{settlement:{state:"succeeded",purchase:{kind:"order",subject:id},captured:null}}));
      await query("update module_orders set total_minor=30000 where id=$1",[subject]);
      await assert.rejects(sync("succeeded"));
      await assert.rejects(reserve({expected_amount:"30000",pending_intent:claim.id}));
      await query("update module_orders set total_minor=25000 where id=$1",[subject]);
      await query("insert into module_payments values('order',$1,'21',25000,'cash','13',now())",[subject]);
      await assert.rejects(sync("succeeded"));
      await query("delete from module_payments where subject_id=$1",[subject]);
      await sync("canceled");
      await sync("canceled");
      await assert.rejects(sync("succeeded"));
      const replacement=await (await reserve({})).json();
      assert.notEqual(replacement.id,claim.id);
      await assert.rejects(reserve({pending_intent:claim.id}));
      await Promise.all([sync("succeeded",{intent:replacement.id}),sync("succeeded",{intent:replacement.id})]);
      await assert.rejects(sync("canceled",{intent:replacement.id}));
      assert.equal((await query("select * from module_payments where subject_id=$1",[subject])).length,1);
    });
  }finally{await pool.query("drop schema "+schema+" cascade");await pool.end()}
});
