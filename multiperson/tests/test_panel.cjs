// Browser harness for the real panel code, with explicit Photoshop/UXP mocks.
const {chromium}=require('playwright');
const fs=require('node:fs');
const path=require('node:path');
const {pathToFileURL}=require('node:url');
const assert=require('node:assert/strict');
const root=path.resolve(__dirname,'../..');
const out=path.join(root,'multiperson/test-output');
const panel=process.env.PERSON_ALIGN_PANEL || path.join(root,'plugin');
const multi=fs.readFileSync(path.join(panel,'multi.js'),'utf8');
const adapter=fs.existsSync(path.join(panel,'macos.js')) ? fs.readFileSync(path.join(panel,'macos.js'),'utf8') : null;

(async()=>{
  fs.mkdirSync(out,{recursive:true});
  const browser=await chromium.launch({headless:true,channel:'msedge'});
  try {
    const page=await browser.newPage({viewport:{width:360,height:900}});
    const errors=[];page.on('pageerror',e=>errors.push(e.message));
    await page.addInitScript(({multi,adapter})=>{
      class Picker extends HTMLElement {
        constructor(){super();this.attachShadow({mode:'open'});this._value='';}
        get value(){return this._value||this.getAttribute('value')||this.querySelector('[selected]')?.getAttribute('value')||'';}
        set value(v){this._value=String(v);if(this.select)this.select.value=this._value;}
        get disabled(){return !!this._disabled;}
        set disabled(v){this._disabled=v;if(this.select)this.select.disabled=v;}
        connectedCallback(){
          this.shadowRoot.innerHTML='<style>:host{display:block}select{width:100%;height:30px;background:#393939;color:#eee;border:1px solid #656565;border-radius:4px;font:12px system-ui}</style><select></select>';
          this.select=this.shadowRoot.querySelector('select');
          this.select.onchange=()=>{this._value=this.select.value;this.dispatchEvent(new Event('change'));};
          const sync=()=>{this.select.innerHTML='';for(const item of this.querySelectorAll('sp-menu-item')){const option=document.createElement('option');option.value=item.getAttribute('value');option.textContent=item.textContent;this.select.appendChild(option);}this.select.value=this.value;this.select.disabled=this.disabled;};
          new MutationObserver(sync).observe(this,{childList:true,subtree:true});sync();
        }
      }
      customElements.define('sp-picker',Picker);
      const source={id:11,name:'原始人物',bounds:{left:0,top:0,right:64,bottom:64}};
      const target={id:22,name:'AI 合成',bounds:{left:0,top:0,right:64,bottom:64}};
      const doc={id:1,width:256,height:256,layers:[source,target],activeLayers:[source]};
      window.mock={doc,source,target,created:[],changed:false};
      doc.createPixelLayer=async options=>{const layer={id:100+mock.created.length,...options,delete:async()=>{}};mock.created.push(layer);return layer;};
      const photoshop={app:{documents:[doc],get activeDocument(){return doc;}},core:{executeAsModal:async fn=>fn()},imaging:{
        getPixels:async options=>({sourceBounds:options.sourceBounds,level:0,imageData:{width:64,height:64,components:4,
          getData:async()=>new Uint8Array(64*64*4).fill(mock.changed?123:255),dispose(){}}}),
        createImageDataFromBuffer:async()=>({dispose(){}}),putPixels:async()=>{}
      }};
      const module={exports:{}},mac={exports:{}};
      const require=id=>{if(id==='photoshop')return photoshop;if(id==='uxp')return {entrypoints:{setup(){}}};if(id==='./multi.js')return module.exports;if(id==='./macos.js')return mac.exports;throw new Error(id);};
      if(adapter) new Function('require','module',adapter)(require,mac);
      new Function('require','module',multi)(require,module);window.require=require;
    },{multi,adapter});
    const requests=[],renderModes=[];let low=false,oneSource=false,serviceVersion='2.0.0';
    const pixel='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=';
    const fixturePath=path.join(out,'four/avatars.json');
    const fixture=fs.existsSync(fixturePath)?JSON.parse(fs.readFileSync(fixturePath,'utf8')):null;
    const people=[1,2,3,4].map(id=>({id,thumbnail:pixel,faceReady:true}));
    function packet(outputMode){const payload=Buffer.alloc(16*16*4,255);const meta=Buffer.from(JSON.stringify({ok:true,outputMode,width:16,height:16,components:4,byteLength:payload.length,bounds:{left:5,top:7}}));const length=Buffer.alloc(4);length.writeUInt32LE(meta.length);return Buffer.concat([length,meta,payload]);}
    await page.route('http://127.0.0.1:8765/**',async route=>{
      const req=route.request(),url=new URL(req.url()).pathname;
      const headers={'Access-Control-Allow-Origin':'*','Access-Control-Allow-Headers':'Content-Type','Access-Control-Allow-Methods':'GET, POST, OPTIONS'};
      if(req.method()==='OPTIONS')return route.fulfill({status:204,headers});
      requests.push(url);let data={ok:true};
      if(url==='/health')data={ok:true,version:serviceVersion,capabilities:['operator-paired-multi'],multiOutputModes:serviceVersion==='2.0.0'?['original','cutout']:undefined};
      if(url==='/multi/detect')data={ok:true,session:'test',source:oneSource?{people:[(fixture?.source.people||people)[0]]}:fixture?.source||{people},target:fixture?.target||{people},countMismatch:false};
      if(url==='/multi/align'){
        const request=req.postDataJSON();
        data={ok:true,results:request.pairs.map(p=>({ok:true,...p,job:`${p.source}-${p.target}`,matrix:[[1,0,0],[0,1,0],[0,0,1]],confidence:low?.51:.91,medianErrorPx:.42,lowConfidence:low}))};
        globalThis.lastPairs=request.pairs;
      }
      if(url==='/align')data={ok:true,matrix:[[1,0,0],[0,1,0],[0,0,1]],confidence:.95,medianErrorPx:.1,modelLabel:'单人基线'};
      if(url==='/multi/render'||url==='/warp'){
        const body=req.postDataBuffer();const header=JSON.parse(body.subarray(4,4+body.readUInt32LE(0)).toString());
        if(url==='/multi/render')renderModes.push(header.outputMode);
        return route.fulfill({status:200,headers,contentType:'application/octet-stream',body:packet(header.outputMode)});
      }
      return route.fulfill({status:200,headers,contentType:'application/json',body:JSON.stringify(data)});
    });
    await page.goto(pathToFileURL(path.join(panel,'index.html')).href);
    await page.click('#setSourceButton');
    await page.evaluate(()=>mock.doc.activeLayers=[mock.target]);
    await page.click('#setTargetButton');
    if(adapter) {
      await page.evaluate(()=>{
        const imaging=window.require('photoshop').imaging;
        mock.read=imaging.getPixels;
        imaging.getPixels=async()=>{throw new Error('Photoshop Error. Code: -32005.')};
      });
      await page.click('#alignButton');
      await page.waitForFunction(()=>document.querySelector('#resultText').textContent.includes('智能对象（-32005）'));
      assert.equal(requests.filter(p=>p==='/align').length,0);
      assert.equal(await page.evaluate(()=>mock.created.length),0);
      await page.evaluate(()=>window.require('photoshop').imaging.getPixels=mock.read);
    }
    await page.click('#alignButton');
    await page.waitForFunction(()=>document.querySelector('#statusText').textContent==='人物对齐完成');
    assert.equal(requests.filter(x=>x==='/align').length,1);
    assert.equal(requests.filter(x=>x.startsWith('/multi/')).length,0,'One-person flow must not call multi');
    assert.equal(await page.evaluate(()=>mock.created.length),1);

    await page.click('#refreshButton');
    assert.equal(await page.locator('#sourceLayerName').textContent(),'未设置');
    assert.equal(await page.locator('#targetLayerName').textContent(),'未设置');
    // The former target can now become the source; no stale role blocks selection.
    await page.click('#setSourceButton');
    assert.equal(await page.locator('#sourceLayerName').textContent(),'AI 合成');
    await page.click('#refreshButton');
    await page.evaluate(()=>mock.doc.activeLayers=[mock.source]);
    await page.click('#setSourceButton');
    await page.evaluate(()=>mock.doc.activeLayers=[mock.target]);
    await page.click('#setTargetButton');
    assert.equal(await page.evaluate(()=>document.querySelector('#multiOutputSelect').value),'original');
    await page.screenshot({path:path.join(out,'panel-reset-2.0.0.png'),fullPage:true});

    await page.evaluate(()=>{const p=document.querySelector('#personCountSelect');p.value='4';p.dispatchEvent(new Event('change'));});
    await page.waitForSelector('#multiPair4');
    assert.equal(await page.locator('.multi-avatar').count(),4);
    await page.click('#alignButton');
    await page.waitForFunction(()=>document.querySelector('#resultText').textContent.includes('请先为目标头像'));
    assert.equal(requests.filter(x=>x==='/multi/align').length,0,'No automatic pairing');
    await page.evaluate(()=>{for(const [target,source] of [[1,4],[2,3],[3,2],[4,1]]){const p=document.querySelector('#multiPair'+target);p.value=String(source);p.dispatchEvent(new Event('change'));}});
    low=true;
    await page.click('#alignButton');
    await page.waitForSelector('#multiConfirmButton:not(.multi-hidden)');
    assert.deepEqual(globalThis.lastPairs,[{source:4,target:1},{source:3,target:2},{source:2,target:3},{source:1,target:4}]);
    assert.equal(requests.filter(x=>x==='/multi/render').length,0,'Low confidence requires confirmation');
    await page.evaluate(()=>{const p=document.querySelector('#multiOutputSelect');p.value='cutout';p.dispatchEvent(new Event('change'));});
    assert.ok(await page.locator('#multiConfirmButton').evaluate(el=>el.classList.contains('multi-hidden')));
    await page.evaluate(()=>{const p=document.querySelector('#multiOutputSelect');p.value='original';p.dispatchEvent(new Event('change'));});
    await page.click('#alignButton');
    await page.waitForSelector('#multiConfirmButton:not(.multi-hidden)');
    await page.locator('#multiSection').screenshot({path:path.join(out,'panel-360.png')});
    await page.click('#multiConfirmButton');
    await page.waitForFunction(()=>document.querySelector('#statusText').textContent==='已生成 4 个人物图层');
    assert.equal(await page.evaluate(()=>mock.created.length),5);
    assert.deepEqual(renderModes,['original','original','original','original']);
    await page.setViewportSize({width:300,height:600});
    await page.locator('#multiSection').screenshot({path:path.join(out,'panel-300.png')});
    const overflow=await page.evaluate(()=>[...document.querySelectorAll('.multi-pair,.multi-avatar,button')].filter(el=>{if(!el.getClientRects().length)return false;const b=el.getBoundingClientRect();return b.right>innerWidth+1||b.left<0;}).map(el=>el.id||el.className));
    assert.deepEqual(overflow,[]);

    oneSource=true;low=false;
    await page.click('#multiDetectButton');
    await page.waitForFunction(()=>document.querySelectorAll('.multi-avatar').length===1);
    assert.equal(await page.locator('.multi-pair').count(),4);
    const rendersBefore=requests.filter(p=>p==='/multi/render').length;
    await page.evaluate(()=>{const p=document.querySelector('#multiPair3');p.value='1';p.dispatchEvent(new Event('change'));});
    assert.ok((await page.locator('#multiSummary').textContent()).includes('其余 3 名目标不处理'));
    await page.click('#alignButton');
    await page.waitForFunction(()=>document.querySelector('#statusText').textContent==='已生成 1 个人物图层');
    assert.deepEqual(globalThis.lastPairs,[{source:1,target:3}]);
    assert.equal(requests.filter(p=>p==='/multi/render').length-rendersBefore,1);
    assert.equal(await page.evaluate(()=>mock.created.length),6);
    await page.locator('#multiSection').screenshot({path:path.join(out,'panel-partial.png')});

    await page.evaluate(()=>{const p=document.querySelector('#multiOutputSelect');p.value='cutout';p.dispatchEvent(new Event('change'));});
    await page.click('#alignButton');
    await page.waitForFunction(()=>document.querySelector('#statusText').textContent==='已生成 1 个人物图层');
    assert.equal(renderModes.at(-1),'cutout');
    assert.ok(await page.evaluate(()=>mock.created.at(-1).name.includes('抠出对齐')));
    low=true;
    await page.click('#alignButton');
    await page.waitForSelector('#multiConfirmButton:not(.multi-hidden)');
    const outputsBeforeReset=renderModes.length;
    await page.click('#refreshButton');
    assert.equal(await page.locator('#sourceLayerName').textContent(),'未设置');
    assert.equal(await page.locator('#targetLayerName').textContent(),'未设置');
    assert.equal(await page.locator('.multi-pair').count(),0);
    assert.equal(await page.locator('.multi-avatar').count(),0);
    assert.equal(await page.locator('#multiSummary').textContent(),'');
    assert.equal(await page.locator('#multiResults').textContent(),'');
    assert.ok(await page.locator('#multiConfirmButton').evaluate(el=>el.classList.contains('multi-hidden')));
    assert.equal(renderModes.length,outputsBeforeReset);
    const beforeDebounce=requests.filter(p=>p==='/multi/detect').length;
    await page.evaluate(()=>{
      mock.doc.activeLayers=[mock.source];document.querySelector('#setSourceButton').click();
      mock.doc.activeLayers=[mock.target];document.querySelector('#setTargetButton').click();
      document.querySelector('#refreshButton').click();
    });
    await page.waitForTimeout(400);
    assert.equal(requests.filter(p=>p==='/multi/detect').length,beforeDebounce,'Reset cancels scheduled detection');
    low=false;
    await page.evaluate(()=>mock.doc.activeLayers=[mock.source]);
    await page.click('#setSourceButton');
    await page.evaluate(()=>mock.doc.activeLayers=[mock.target]);
    await page.click('#setTargetButton');
    await page.waitForSelector('#multiPair3');
    await page.evaluate(()=>{const p=document.querySelector('#multiPair3');p.value='1';p.dispatchEvent(new Event('change'));});

    await page.evaluate(()=>mock.changed=true);
    await page.click('#alignButton');
    await page.waitForFunction(()=>document.querySelector('#resultText').textContent.includes('输入图层已改变'));
    assert.equal(await page.locator('.multi-pair').count(),0);
    serviceVersion='1.1.1';
    const scansBefore=requests.filter(p=>p==='/multi/detect').length;
    await page.click('#multiDetectButton');
    await page.waitForFunction(()=>document.querySelector('#resultText').textContent.includes('不支持原图对齐选项'));
    assert.equal(requests.filter(p=>p==='/multi/detect').length,scansBefore);
    assert.deepEqual(errors,[]);
    console.log('PASS: original default, cutout opt-in, reset both layers/avatars/pairs/pending/timer, reselect, single route, partial pairs, confidence gate, stale/old-service guards, 300/360px layouts. Photoshop APIs are mocked.');
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
