// Re-render exactly the same HTML/CSS with the recorded public state. No OS screen capture.
const fs = require('node:fs'), path = require('node:path'), {pathToFileURL} = require('node:url');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {chromium} = require('playwright-core');
const root = path.resolve(__dirname,'../..');
const dir = path.resolve(process.argv[2]), stage=path.join(dir,'.frames');
const fps = 10;
function encoder(name) {
  const proc = spawn(process.env.FFMPEG,['-nostdin','-loglevel','error','-y','-f','mjpeg',
    '-framerate', String(fps),'-i','pipe:0','-an','-vcodec','libx264','-pix_fmt','yuv420p',
    '-preset','veryfast','-crf','17','-threads','3','-movflags','+faststart',path.join(dir,name+'.partial.mp4')],
    {stdio:['pipe','ignore','inherit']});
  proc.stdin.on('error',()=>{});
  const ended=once(proc,'exit');
  return { async push(buf, count) {
      for(let i=0;i<count;i++){
        if(proc.exitCode!==null||proc.stdin.destroyed)throw Error(name+' encoder stopped');
        if(!proc.stdin.write(buf))await once(proc.stdin,'drain');
      }
    }, async close(){
      proc.stdin.end();
      const [code]=await ended;
      if(code!==0)throw Error(name+' encode failed: '+code);
      fs.renameSync(path.join(dir,name+'.partial.mp4'), path.join(dir,name+'.mp4'));
    }, stop(){if(proc.exitCode===null)proc.kill('SIGTERM')} };
}
async function run(){
  const rows=fs.readFileSync(path.join(dir,'states.jsonl'),'utf8').trim().split('\n').map(JSON.parse);
  // Older recordings stored the device only in the episode configuration.
  const {gpu}=JSON.parse(fs.readFileSync(path.join(dir,'config.json'),'utf8'));
  for(const row of rows) row.gpu??=gpu;
  const exec=process.env.CAPX_CHROMIUM||path.join(root,'.runtime/tools/chromium');
  const browser=await chromium.launch({executablePath:exec,headless:true,args:['--disable-gpu','--disable-dev-shm-usage','--no-sandbox','--disable-background-networking']});
  const encoders=[];
  try{
    const tab=await browser.newPage({viewport:{width:1440,height:900},offline:true});
    await tab.goto(pathToFileURL(path.join(root,'frontend/index.html')).href+'#replay');
    const gui=encoder('gui');
    encoders.push(gui);
    const privateView=rows[0].task==='blind_pick_balls';
    const streams=(privateView?['observer']:['head','wrist'])
      .filter(k=>fs.existsSync(path.join(stage,rows[0].frame.seq+'-'+k+'.jpg')))
      .map(k=>{
        const video=encoder(k==='wrist'?'wrist':'external');
        encoders.push(video);
        return {k,video};
      });
    let total=0;
    for(const [i,row] of rows.entries()){
      const bytes = k=>fs.readFileSync(path.join(stage,row.frame.seq+'-'+k+'.jpg'));
      const images={};
      for(const stream of streams){
        stream.frame=bytes(stream.k);
        if(!privateView)images[stream.k]='data:image/jpeg;base64,'+stream.frame.toString('base64');
      }
      for(const side of ['left','right']){
        if(row.frame.tactile?.[side]?.png_bytes){
          const png=fs.readFileSync(path.join(stage,row.frame.seq+'-'+side+'.png'));
          images[side]='data:image/png;base64,'+png.toString('base64');
        }
      }
      await tab.evaluate(async ([state,frames])=>{
        window.paint(state,frames);
        await Promise.all([...document.images].filter(img=>img.hasAttribute('src')).map(img=>img.decode()));
      },[row,images]);
      const shot=await tab.screenshot({type:'jpeg',quality:94,animations:'disabled'});
      const dt=rows[i+1]?rows[i+1].elapsed_s-row.elapsed_s:1;
      const repeat=Math.max(1,Math.round(Math.min(2,dt)*fps));
      await Promise.all([gui.push(shot,repeat),...streams.map(s=>s.video.push(s.frame,repeat))]);
      total+=repeat;
    }
    await Promise.all(encoders.map(e=>e.close()));
    console.log('Saved',encoders.length,'videos',total,'frames at',fps,'fps.');
  }finally{
    encoders.forEach(e=>e.stop());
    await browser.close();
  }
}
run().catch(e=>{console.error(e);process.exitCode=1});
