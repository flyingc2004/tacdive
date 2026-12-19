// Offline Chromium checks for all controls. The replay page has no connection to Isaac.
const assert = require('node:assert/strict');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('playwright-core');
const root = path.resolve(__dirname,'..');

async function main(){
  const browser = await chromium.launch({executablePath:process.env.CAPX_CHROMIUM ||
    path.join(root,'.runtime/tools/chromium'),args:['--disable-gpu','--disable-dev-shm-usage']});
  try {
    const p=await browser.newPage({offline:true,viewport:{width:1280,height:800}});
    p.setDefaultTimeout(2500);
    const errors=[];
    p.on('pageerror',e=>errors.push(e.message));
    await p.goto(pathToFileURL(path.join(root,'frontend/index.html')).href+'#replay');
    await p.evaluate(()=>{
      window.messages=[];
      window.post=(endpoint,data)=>window.messages.push({endpoint,...data});
      const cam={width:480,height:270,selectable:true};
      window.data={status:'READY',gpu:2,geometry_available:true,
        frame:{step:12,seq:2,cameras:{head:cam,wrist:cam},grip:.05,position:[.4,.01,.171],quaternion_wxyz:[0,1,0,0],
        centre:[.4,.01,.04]},view:{primary:'head',step:5,angle:5},episode_id:'test',seed:42,
        command_count:2,sim_time_s:1,connected:true,history:[
          {action:'move_delta',status:'COMPLETED',params:{dz:.05},centre_delta_m:[0,0,.051]},
          {action:'close_gripper',status:'COMPLETED',params:{},grip:.046}
        ]};
      const frame=document.createElement('canvas');
      frame.width=480;frame.height=270;
      const image=frame.toDataURL();
      window.show=fields=>window.paint({...window.data,...fields},{head:image,wrist:image});
      window.show({});
    });
    const last=()=>p.evaluate(()=>window.messages.at(-1));
    assert.equal(await p.innerText('#gpu'),'GPU 2');
    await p.evaluate(()=>window.show({gpu:7}));
    assert.equal(await p.innerText('#gpu'),'GPU 7');
    await p.evaluate(()=>window.show({}));
    assert.match(await p.innerText('#log'),/Actual \+51.0 mm/);
    assert.match(await p.innerText('#log'),/Opening 4\.6%/);
    assert.deepEqual(await p.locator('#panels button:visible').allTextContents(),['Move','Pose','Gripper']);
    assert.equal(await p.innerText('#panels [aria-pressed=true]'),'Move');
    for(const panel of ['jog','delta','move']){
      await p.evaluate(panel=>window.show({view:{...window.data.view,panel,form:{dy:-2.5,coord:'ee'}}}),panel);
      assert(await p.isVisible('#steps'));
      assert(await p.isVisible('#reviewDelta'));
      assert.equal(await p.inputValue('#dy'),'-2.5');
      assert.equal(await p.inputValue('#coord'),'ee');
      assert(await p.isHidden('#open'));
      assert(await p.isHidden('#threshold'));
    }
    for(const panel of ['pose','grip','move']){
      await p.click('[data-panel="'+panel+'"]');
      assert.equal(await p.locator('.panel:visible').count(),1);
      assert(await p.isVisible('#'+panel+'Panel'));
      assert(await p.isVisible('#grip'));
      assert.equal(await p.isVisible('#open'),panel==='grip');
      assert(await p.evaluate(()=>[...document.querySelectorAll('#controls,.panel:not([hidden]),.panel:not([hidden]) button')]
        .every(el=>el.scrollHeight<=el.clientHeight+1 && el.scrollWidth<=el.clientWidth+1)));
    }
    assert.equal(await p.inputValue('#dy'),'-2.5');
    assert.equal(await p.evaluate(()=>window.messages.length),0);
    for (const mm of [2,5,10,50]){
      await p.click('#steps button[value="'+mm+'"]');
      for (const axis of ['x','y','z']) for(const sign of [-1,1]){
        await p.click('[data-axis="'+axis+'"][data-sign="'+sign+'"]');
        const r=await last();
        assert.equal(r.action,'move_delta');
        assert.deepEqual(r.params,{['d'+axis]:sign*mm/1000,coord:'world'});
      }
    }
    for(const deg of [5,15]){
      await p.click('#angles button[value="'+deg+'"]');
      for(const [i,name] of ['Roll','Pitch','Yaw'].entries())for(const sign of [-1,1]){
        await p.click('[aria-label="'+name+(sign>0?' plus':' minus')+'"]');
        const r=await last();
        assert.equal(r.action,'rotate_ee');
        assert.deepEqual(r.params,{axis:'xyz'[i],angle_rad:sign*deg*Math.PI/180});
      }
    }
    // Quick actions never consume edited custom fields or the tool-axis selector.
    assert.equal(await p.inputValue('#dy'),'-2.5');
    assert.equal(await p.inputValue('#coord'),'ee');
    await p.click('[data-panel="grip"]');
    for(const grip of ['open','close']){
      await p.click('#'+grip);
      assert.equal((await last()).action,grip+'_gripper');
    }
    for(const depth of [28.5,27,26]){
      await p.click('#depths button[value="'+depth+'"]');
      await p.click('#close');
      assert.deepEqual((await last()).params,{force_threshold:depth,use_adaptive_grasp:true});
    }
    assert(await p.isDisabled('#go'));
    await p.click('#swap');
    await p.click('#field');
    const pick=await last();
    assert.equal(pick.endpoint,'preview');
    assert.equal(pick.camera,'wrist');
    assert(Math.abs(pick.x-240)<=1&&Math.abs(pick.y-135)<=1);
    await p.evaluate(()=>window.show({preview:{id:'abc',camera:'head',x:20,y:50,centre:[.4,0,.05]}}));
    await p.click('#go');
    assert.equal((await last()).params.preview_id,'abc');
    await p.click('[data-panel="pose"]');
    await p.click('#readObject');
    assert.deepEqual(await last(),{endpoint:'object_pose',object_name:'block'});
    await p.fill('#object','blue_plate');
    assert(await p.isDisabled('#readGrasp'));
    await p.fill('#object','block');
    await p.click('#readGrasp');
    assert.deepEqual(await last(),{endpoint:'grasp_pose',object_name:'block'});
    await p.click('#readEE');
    assert.equal(await p.inputValue('#pz'),'171');
    await p.selectOption('#reference','centre');
    assert.equal(await p.inputValue('#pz'),'40');
    await p.fill('#px','410');
    await p.fill('#approach','25');
    await p.click('#reviewPose');
    assert.deepEqual(await last(),{endpoint:'plan',action:'goto_pose',params:{
      position:[.41,.01,.04],quaternion_wxyz:[0,1,0,0],z_approach:.025,reference:'centre'}});
    await p.evaluate(()=>window.confirmPlan({...window.messages.at(-1),frame_seq:2,
      centre:[.41,.01,.04],flange:[.41,.01,.171]},window.data));
    assert.match(await p.innerText('#planDetails'),/171\.0 mm/);
    await p.click('#cancel');
    assert.equal((await last()).endpoint,'plan');
    await p.click('[data-panel="move"]');
    await p.selectOption('#coord','ee');
    await p.fill('#dy','-2.5');
    await p.click('#reviewDelta');
    assert.deepEqual((await last()).params,{dx:0,dy:-.0025,dz:0,coord:'ee'});
    await p.fill('#drz','0.06');
    await p.click('#reviewDelta');
    assert.deepEqual((await last()).params,{dx:0,dy:-.0025,dz:0,coord:'ee',drz:.06});
    await p.selectOption('#coord','world');
    await p.click('#reviewDelta');
    const plan=await last();
    assert.equal(plan.endpoint,'plan');
    await p.evaluate(()=>window.confirmPlan({...window.messages.at(-1),frame_seq:2},window.data));
    assert.match(await p.innerText('#planDetails'),/around the origin/);
    await p.click('#yes');
    assert.equal((await last()).endpoint,'actions');
    assert.equal((await last()).action,'move_delta');
    assert.deepEqual((await last()).params,plan.params);
    await p.click('#zeroDelta');
    assert.equal(await p.inputValue('#dy'),'0');
    assert.equal(await p.inputValue('#drz'),'0');
    await p.click('[data-panel="grip"]');
    await p.click('#useGrip');
    await p.click('#less');
    await p.click('#reviewGrip');
    assert.deepEqual(await last(),{endpoint:'plan',action:'close_gripper',params:{position:.03,use_adaptive_grasp:false}});
    await p.fill('#opening','38.5');
    await p.click('#reviewGrip');
    assert.deepEqual(await last(),{endpoint:'plan',action:'open_gripper',params:{position:.385}});
    await p.fill('#threshold','27.6');
    await p.click('#reviewDepth');
    assert.deepEqual((await last()).params,{use_adaptive_grasp:true,force_threshold:27.6});
    await p.evaluate(()=>window.show({geometry_available:false}));
    await p.click('[data-panel="pose"]');
    assert(await p.isDisabled('#readObject'));
    assert(await p.isDisabled('#readGrasp'));
    assert(await p.isEnabled('#reviewPose'));
    for(const id of ['reset','finish']){
      await p.click('#'+id);await p.click('#yes');
      assert.equal((await last()).endpoint,id);
    }
    await p.evaluate(()=>window.show({status:'EXECUTING'}));
    for(const control of ['#go','#open','#close','#reset','#finish','#reviewPose','#more','#threshold',
      '#readObject','#readEE','#reviewDelta','[data-axis="z"][data-sign="1"]']){
      assert(await p.isDisabled(control));
    }
    // Decode the same two-camera wire format, with the optional PNG suffixes.
    await p.evaluate(()=>{
      window.showTouch=(mode,missing=false)=>{
        const pad=(side)=>({depth_mm:28.571,png_bytes:1,...(mode==='features'?{
          contact:true,marker_displacement_px:.87,marker_coherence:.401,
          marker_shear_dx:side*.4963,marker_shear_dy:-.0081,marker_anisotropy:1.0213
        }:{})});
        const meta={...window.data,tactile_mode:mode,frame:{...window.data.frame}};
        const bytes=[10,20,21];
        if(mode!=='off'){
          meta.frame.tactile={left:pad(1),right:missing?{png_bytes:0,depth_mm:null}:pad(-1)};
          bytes.push(31);
          if(!missing)bytes.push(32);
        }
        const text=new TextEncoder().encode(JSON.stringify(meta));
        const message=new Uint8Array(8+text.length+bytes.length);
        const lengths=new DataView(message.buffer);
        lengths.setUint32(0,text.length);
        lengths.setUint32(4,1);
        message.set(text,8);
        message.set(bytes,8+text.length);
        const create=URL.createObjectURL;
        const blobs=[];
        URL.createObjectURL=(blob)=>{blobs.push(blob);return 'data:,'};
        try{window.paint(...window.readPacket(message.buffer))}finally{URL.createObjectURL=create}
        return Promise.all(blobs.map(async b=>[b.type,...new Uint8Array(await b.arrayBuffer())]));
      };
    });
    const cameras=[['image/jpeg',10],['image/jpeg',20,21]];
    const both=[...cameras,['image/png',31],['image/png',32]];
    assert.deepEqual(await p.evaluate(()=>window.showTouch('features')),both);
    assert.match(await p.innerText('#touch'),/28\.571 mm/);
    assert.match(await p.innerText('#features'),/\+0\.4963.*-0\.4963/);
    assert.equal(await p.innerText('#touchStamp'),'GelSight · STEP 12');
    const padSize=()=>p.locator('.gel img').evaluateAll(imgs=>imgs.map(i=>[i.offsetWidth,i.offsetHeight]));
    const dimensions=await padSize();
    for(const mode of ['features','raw']){
      assert.deepEqual(await p.evaluate(mode=>window.showTouch(mode),mode),both);
      assert.equal(await p.isVisible('#features'),mode==='features');
      assert.deepEqual(await padSize(),dimensions);
      for(const panel of ['pose','move','grip']){
        await p.click('[data-panel="'+panel+'"]');
        assert(await p.isVisible('#touch'));
        assert(await p.evaluate(()=>[...document.querySelectorAll('.sensing .card,#touch table:not([hidden]),#touch td')]
          .every(n=>n.scrollWidth<=n.clientWidth+1 && n.scrollHeight<=n.clientHeight+1)));
      }
      await p.click('#swap');
      await p.click('#field');
      assert.equal((await last()).camera,'wrist');
      assert(Math.abs((await last()).x-240)<=1);
    }
    assert(!/Shear|Displacement|Coherence|Contact flag|Anisotropy/.test(await p.innerText('#touch')));
    assert(!/0\.4963/.test(await p.textContent('#features')));
    assert.deepEqual(await p.evaluate(()=>window.showTouch('features',true)),both.slice(0,-1));
    assert.equal(await p.getAttribute('#rightPad','src'),null);
    assert.equal(await p.innerText('#rightDepth'),'—');
    assert.deepEqual(await p.evaluate(()=>window.showTouch('off')),cameras);
    assert(await p.isHidden('#touch'));
    await p.evaluate(()=>window.show({task:'bulb_tightening',tasks:{bulb_tightening:'Bulb',blind_pick_balls:'Blind box'},
      objects:['light_bulb'],grasps:['light_bulb'],geometry_used:true}));
    await p.click('#turnTab');
    await p.fill('#turn','-90');await p.fill('#turnSteps','12');await p.click('#reviewTurn');
    assert.deepEqual((await last()).params,{angle_rad:-Math.PI/2,steps:12});
    await p.fill('#feed','-2.5');await p.click('#reviewTurn');
    assert.equal((await last()).params.feed_lead_m,-.0025);
    await p.selectOption('#task','blind_pick_balls');await p.selectOption('#mode','features');
    await p.fill('#seed','0');await p.click('#load');await p.click('#yes');
    const load=await last();
    assert.equal(load.endpoint,'switch');assert.equal(load.task,'blind_pick_balls');
    assert.equal(load.seed,0);assert.equal(load.tactile_mode,'features');
    await p.evaluate(()=>window.show({task:'blind_pick_balls',geometry_available:false,objects:[],grasps:[],
      frame:{...window.data.frame,cameras:{}},request:{box_center_m:[.4,.1],bowl_center_m:[.49,-.34]}}));
    assert.equal(await p.getAttribute('#primary','src'),null);
    assert.equal(await p.getAttribute('#secondary','src'),null);
    assert(await p.isHidden('#swap'));assert(await p.isHidden('#turnTab'));
    assert.match(await p.innerText('#bounds'),/490 \/ -340/);
    await p.evaluate(()=>window.show({status:'EXECUTING'}));
    assert(await p.isDisabled('#load'));
    assert.deepEqual(errors,[]);
    console.log('Offline controls passed, including movement, legacy views, pose, gripper, cameras, tactile modes and locks.');
  }finally{await browser.close()}
}
main().catch(err=>{console.error(err);process.exitCode=1});
