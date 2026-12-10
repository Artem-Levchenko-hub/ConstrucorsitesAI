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
test("upgrading preserves grants, new members start read-only and old administrator links stay revoked", {skip:!modules||!connectionString},async()=>{
  const ts=require(path.join(modules,"typescript"));
  const {Pool}=require(path.join(modules,"pg"));
  const schema="team_"+randomUUID().replaceAll("-","");
  const pool=new Pool({connectionString,options:"-c search_path="+schema+",public"});
  const admin={id:"13",role:"admin"},customer={id:"21",role:"customer"},staff={id:"21",role:"staff"};
  const installed=["cart","orders","payments","catalog","reminders"];
  const deps={
    "node:crypto":require("node:crypto"),zod:require(path.join(modules,"zod")),
    "@/lib/db":{pool},"./actor":{requireModuleAdmin:async()=>admin,resolveModuleActor:async()=>customer},
    "next/cache":{revalidatePath(){}}, "next/navigation":{redirect:where=>{throw Error(where)}},
    "./navigation":{sectionHref:(_,q)=>q.team},
    "./composition.json":{install_order:installed},
    "@/lib/modular/composition.json":{install_order:installed,composition:{integrations:["yookassa","max-notifications"]}},
  };
  function load(file){
    const exports={};
    const output=ts.transpileModule(read(file+".ts"),{compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022,esModuleInterop:true}}).outputText;
    new Function("exports","require",output)(exports,key=>deps[key]);
    return exports;
  }
  const access=deps["./access"]=deps["@/lib/modular/access"]=load("common/src/lib/modular/access");
  deps["./business-trial"]=deps["@/lib/modular/business-trial"]=load("common/src/lib/modular/business-trial");
  deps["./transaction"]=deps["@/lib/modular/transaction"]=load("common/src/lib/modular/transaction");
  const team=load("common/src/lib/modular/team-actions");
  const query=(...args)=>pool.query(...args).then(r=>r.rows);
  await query("create schema "+schema);
  try{
    const dirs=["common","integrations/transactions",...fs.readdirSync(path.join(root,"modules")).map(name=>"modules/"+name)];
    const sql=dirs.filter(dir=>fs.existsSync(path.join(root,dir,"drizzle"))).flatMap(dir=>fs.readdirSync(path.join(root,dir,"drizzle")).filter(n=>n.endsWith(".sql")).map(n=>[n,dir]));
    // Simulate deployment over the last schema without per-area staff grants.
    for(const [name,dir] of sql.sort()) if(parseInt(name,10)<172) await query(read(dir+"/drizzle/"+name));
    await query("insert into module_team(max_user_id,role) values('13','admin'),('99','staff')");
    const [existing]=await query("select * from module_team where max_user_id='99'");
    for(const [name,dir] of sql.sort()) if(parseInt(name,10)>=172) await query(read(dir+"/drizzle/"+name));
    assert.deepEqual((await query("select * from module_team where max_user_id='99'"))[0],existing);
    for(const area of Object.keys(access.areas))assert.equal(await access.staffCanWrite(pool,{id:"99",role:"staff"},area),true);
    const issue=()=>team.invite({message:""},form({label:"Анна",bot:"example_bot"}));
    const apply=token=>team.applyInvite("",form({token}));
    const owner={id:"preview",role:"admin"};
    let actor=admin;
    deps["./actor"].requireModuleAdmin=async()=>actor;
    const change=(input,result)=>assert.rejects(team.updateMember(form(input)),new RegExp(result));
    const member=async id=>(await query("select max_user_id as \"user\",granted_at::text as membership,role as previous from module_team where max_user_id=$1",[id]))[0];
    const old=await issue();
    assert.match(await apply(old.token),/Заявка отправлена/);
    const pending=(await query("select id from module_team_invites"))[0];
    const open=await issue();
    actor=owner;
    const version=await member("13");
    await change({...version,role:"staff"},"joined");
    assert.equal((await query("select * from module_team_invites where closed_at is null")).length,0);
    for(const area of Object.keys(access.areas))assert.equal(await access.staffCanWrite(pool,{id:"13",role:"staff"},area),false);
    await change({user:"13",role:"admin"},"unchanged");
    await change({...await member("13"),role:"admin"},"updated");
    await change({...version,role:"staff"},"unchanged");
    assert.match(await apply(open.token),/Код не подходит/);
    await assert.rejects(team.decideInvite(form({invite:pending.id,decision:"approve",applicant:"21"})),/stale/);
    actor=admin;
    const stale=await issue();
    await query("update module_team set granted_at=clock_timestamp() where max_user_id='13'");
    assert.match(await apply(stale.token),/Код не подходит/);
    const eligible=await issue();
    assert.match(await apply(eligible.token),/Заявка отправлена/);
    const row=(await query("select id from module_team_invites where closed_at is null and applicant='21'"))[0];
    actor=owner;
    await query("update module_team set role='staff' where max_user_id='13'");
    await assert.rejects(team.decideInvite(form({invite:row.id,decision:"approve",applicant:"21"})),/stale/);
    await change({user:"21",role:"staff"},"joined");
    for(const area of Object.keys(access.areas))assert.equal(await access.staffCanWrite(pool,staff,area),false);
    const m=await member("21");
    await assert.rejects(team.saveLimits(form({...m,previous:Object.keys(access.areas).sort().join(","),orders:"on"})),/updated/);
    assert.equal(await access.staffCanWrite(pool,staff,"orders"),true);
    await change({user:"21",role:"staff"},"unchanged");
    assert.equal(await access.staffCanWrite(pool,staff,"orders"),true);
    const invite=await issue();
    await change({...m,role:"remove"},"updated");
    assert.match(await apply(invite.token),/Заявка отправлена/);
    const id=(await query("select id from module_team_invites where closed_at is null and applicant='21'"))[0].id;
    await assert.rejects(team.decideInvite(form({invite:id,decision:"approve",applicant:"99"})),/stale/);
    await assert.rejects(team.decideInvite(form({invite:id,decision:"approve",applicant:"21"})),/joined/);
    assert.equal(await access.staffCanWrite(pool,staff,"orders"),false);
  } finally {await query("drop schema "+schema+" cascade"); await pool.end();}
});
