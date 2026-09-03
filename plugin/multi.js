/* Optional controller: a one-person selection never calls a multi endpoint. */
const {app, core, imaging}=require("photoshop");

function createController(api) {
  const $=api.byId;
  let scan=null, sourcePreview=null, targetPreview=null, identity=null, pending=null, timer=null;
  let previousCount=1;
  const pick=(id,fallback)=>$(id).value || fallback;
  const count=()=>Number(pick("personCountSelect","1"));
  const enabled=()=>count()>1;

  function clearPending() {
    pending=null;$("multiConfirmButton").classList.add("multi-hidden");
  }
  function invalidate() {
    if(timer) clearTimeout(timer);
    timer=null;
    clearPending();
    if(scan) post("/multi/release",{session:scan.session}).catch(()=>{});
    scan=null;sourcePreview=null;targetPreview=null;identity=null;
    $("multiSources").innerHTML="";$("multiPairs").innerHTML="";
    $("multiSummary").textContent="";$("multiResults").textContent="";
    $("multiCountLabel").textContent="人物配对";
  }
  function busy(on) {
    api.setBusy(on);
    for(const node of document.querySelectorAll("#multiSection button, #multiSection sp-picker, #personCountSelect, #prioritySelect, #modeSelect, #qualitySelect, #opacityInput")) node.disabled=on;
  }
  function post(path,data) {
    return api.serviceJson(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
  }
  function currentIdentity(layers) {
    const {documentRef,sourceLayer,targetLayer}=layers;
    return JSON.stringify([documentRef.id,sourceLayer.id,targetLayer.id,
      api.numberValue(documentRef.width),api.numberValue(documentRef.height),count()]);
  }
  function same(a,b) {
    if(!a||!b||JSON.stringify(a.meta)!==JSON.stringify(b.meta)||a.pixels.length!==b.pixels.length) return false;
    for(let i=0;i<a.pixels.length;i++) if(a.pixels[i]!==b.pixels[i]) return false;
    return true;
  }
  function fill(picker,items) {
    const menu=document.createElement("sp-menu");menu.setAttribute("slot","options");
    for(const item of items) {
      const option=document.createElement("sp-menu-item");
      option.setAttribute("value",String(item.id));option.textContent=item.label;
      if(item.id===0) option.setAttribute("selected","");
      menu.appendChild(option);
    }
    picker.appendChild(menu);picker.value="0";
  }
  function selectionSummary() {
    if(!scan) return;
    const chosen=scan.target.people.filter(p=>Number($(`multiPair${p.id}`).value||0)>0).length;
    const skipped=scan.target.people.length-chosen;
    $("multiSummary").textContent=chosen ? `已匹配 ${chosen} 组；其余 ${skipped} 名目标不处理。` : "未选择配对";
    $("multiSummary").className="multi-summary";
  }
  function drawPeople() {
    $("multiCountLabel").textContent=`原图 ${scan.source.people.length} 人 · 目标 ${scan.target.people.length} 人`;
    for(const p of scan.source.people) {
      const card=document.createElement("div");card.className="multi-avatar";
      const img=document.createElement("img");img.src=p.thumbnail;img.alt=`原人物 A${p.id}`;
      const label=document.createElement("span");label.textContent=`A${p.id}`;
      card.appendChild(img);card.appendChild(label);$("multiSources").appendChild(card);
    }
    for(const target of scan.target.people) {
      const row=document.createElement("div");row.className="multi-pair";
      const targetImg=document.createElement("img");targetImg.src=target.thumbnail;targetImg.alt=`目标 B${target.id}`;
      const label=document.createElement("span");label.className="multi-target";label.textContent=`B${target.id}`;
      const picker=document.createElement("sp-picker");picker.id=`multiPair${target.id}`;
      fill(picker,[{id:0,label:"未配对"},...scan.source.people.map(p=>({id:p.id,label:`原图 A${p.id}${p.faceReady?"":" · 躯干定位"}`}))]);
      const sourceImg=document.createElement("img");sourceImg.className="multi-source-preview";sourceImg.style.visibility="hidden";
      picker.addEventListener("change",()=>{
        clearPending();$("multiResults").textContent="";
        const source=scan.source.people.find(p=>p.id===Number(picker.value));
        sourceImg.style.visibility=source?"visible":"hidden";
        if(source) {sourceImg.src=source.thumbnail;sourceImg.alt=`已选原人物 A${source.id}`;}
        selectionSummary();
      });
      row.appendChild(targetImg);row.appendChild(label);row.appendChild(picker);row.appendChild(sourceImg);
      $("multiPairs").appendChild(row);
    }
    $("multiSummary").textContent=scan.countMismatch ? `检测到 ${scan.target.people.length} 名目标，本次最多对齐 ${count()} 组；未配对的人不处理。` : "未选择配对";
    $("multiSummary").className=`multi-summary${scan.countMismatch?" warning":""}`;
  }
  async function detect() {
    if(!enabled()||api.state.busy) return;
    try {
      const layers=api.resolveLayers();
      busy(true);invalidate();
      api.setStatus("正在检测人物", "working", "识别脸部及躯干，生成配对头像");
      const health=await api.serviceJson("/health");
      if(!health.capabilities||!health.capabilities.includes("operator-paired-multi")) throw new Error("当前仍是旧版单人服务，请关闭旧服务并启动 2.0.0 本地服务。");
      if(!Array.isArray(health.multiOutputModes)||!["original","cutout"].every(mode=>health.multiOutputModes.includes(mode))) throw new Error("当前本地服务不支持原图对齐选项，请安装 2.0.0 并关闭旧服务，再启动新版服务。");
      const before=currentIdentity(layers);
      const a=await api.readLayerPixels(layers.documentRef,layers.sourceLayer,2048);
      const b=await api.readLayerPixels(layers.documentRef,layers.targetLayer,2048);
      if(currentIdentity(api.resolveLayers())!==before) throw new Error("文档或图层已切换，请重新检测。");
      const data=await api.serviceJson("/multi/detect",{method:"POST",headers:{"Content-Type":"application/octet-stream"},
        body:api.encodePacket({source:a.meta,target:b.meta,personCount:count()},[a.pixels,b.pixels]).buffer});
      if(currentIdentity(api.resolveLayers())!==before) throw new Error("文档或图层已切换，请重新检测。");
      scan=data;sourcePreview=a;targetPreview=b;identity=before;
      drawPeople();api.setStatus("请确认人物对应关系",scan.countMismatch?"warning":"success");
    } catch(error) {invalidate();api.setStatus("人物检测未完成","error",error.message || String(error));}
    finally {busy(false);}
  }
  function layersChanged() {
    if(!enabled()||api.state.busy) return;
    invalidate();if(timer) clearTimeout(timer);
    if(api.state.source&&api.state.target) timer=setTimeout(detect,250);
  }
  function pairs() {
    if(!scan) throw new Error("尚未检测人物，请先等待检测完成或点击重新检测。");
    const result=[];
    for(const target of scan.target.people) {
      const source=Number($(`multiPair${target.id}`).value || 0);
      if(source) result.push({source,target:target.id});
    }
    if(!result.length) throw new Error("请先为目标头像选择对应的原图人物。");
    if(result.length>count()) throw new Error(`本次最多选择 ${count()} 组配对。`);
    return result;
  }
  function options() {
    return {priority:pick("prioritySelect","face"),mode:pick("modeSelect","auto"),
      outputMode:pick("multiOutputSelect","original"),
      interpolation:pick("qualitySelect","lanczos"),
      opacity:Math.max(1,Math.min(100,Number($("opacityInput").value)||100))};
  }
  async function verifyInputs() {
    const layers=api.resolveLayers();
    if(identity!==currentIdentity(layers)) {invalidate();throw new Error("文档、图层或人数已变化，请重新检测。");}
    const a=await api.readLayerPixels(layers.documentRef,layers.sourceLayer,2048);
    const b=await api.readLayerPixels(layers.documentRef,layers.targetLayer,2048);
    if(!same(a,sourcePreview)||!same(b,targetPreview)) {invalidate();throw new Error("检测后输入图层已改变，请重新检测人物。");}
    if(identity!==currentIdentity(api.resolveLayers())) throw new Error("文档已变化，操作停止。");
    return layers;
  }
  function description(result) {
    const label=`A${result.source} → B${result.target}`;
    if(!result.ok) return `${label}：${result.error}`;
    const confidence=Math.round((result.confidence||0)*100);
    const error=result.denseMedianErrorPx??result.contourTrimmedMeanErrorPx??result.weightedMedianErrorPx??result.medianErrorPx;
    return `${label} · 置信度 ${confidence}%\n拟合误差 ${Number(error).toFixed(2)}px${result.lowConfidence?" · 需核对":""}`;
  }
  async function writeLayer(documentRef,packet,name,opacity) {
    const {header,payload}=packet;
    if(!header.ok||header.components!==4||payload.byteLength!==header.byteLength||header.width*header.height*4!==payload.byteLength) throw new Error("返回图像长度错误。");
    await core.executeAsModal(async()=>{
      if(!app.documents.length||app.activeDocument.id!==documentRef.id) throw new Error("当前文档已切换，停止输出。");
      const data=await imaging.createImageDataFromBuffer(payload,{width:header.width,height:header.height,components:4,chunky:true,colorSpace:"RGB",colorProfile:"sRGB IEC61966-2.1"});
      let layer;
      try {
        layer=await documentRef.createPixelLayer({name,opacity});
        await imaging.putPixels({documentID:documentRef.id,layerID:layer.id,imageData:data,replace:true,
          targetBounds:{left:header.bounds.left,top:header.bounds.top},commandName:name});
      } catch(error) {if(layer) {try {await layer.delete();} catch(_) {}} throw error;}
      finally {data.dispose();}
    },{commandName:name});
  }
  async function output(results,layers,settings) {
    const b=api.layerBounds(layers.sourceLayer);
    if((b.right-b.left)*(b.bottom-b.top)>60000000) throw new Error("多人原图层超过 6000 万像素，请先缩小图层区域。");
    const full=await api.readLayerPixels(layers.documentRef,layers.sourceLayer,null);
    let completed=0, failed=0;const lines=[];
    for(const result of results) {
      if(!result.ok) {failed++;lines.push(description(result));continue;}
      try {
        if(identity!==currentIdentity(api.resolveLayers())) throw new Error("当前文档或图层已变化。");
        api.setStatus(`正在输出 A${result.source} → B${result.target}`,"working");
        const header={session:scan.session,job:result.job,source:full.meta,interpolation:settings.interpolation,outputMode:settings.outputMode,
          document:{width:Math.round(api.numberValue(layers.documentRef.width)),height:Math.round(api.numberValue(layers.documentRef.height))}};
        const response=await fetch("http://127.0.0.1:8765/multi/render",{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:api.encodePacket(header,[full.pixels]).buffer});
        if(!response.ok) {const error=await response.json();throw new Error(error.error||"输出请求失败。");}
        const packet=api.decodePacket(await response.arrayBuffer());
        if(packet.header.outputMode!==settings.outputMode) throw new Error("服务返回的输出方式不一致，请更新本地服务后重试。");
        const outputLabel=settings.outputMode==="cutout"?"抠出对齐":"原图对齐";
        await writeLayer(layers.documentRef,packet,`${layers.sourceLayer.name} - ${outputLabel} A${result.source} 到 B${result.target}`,settings.opacity);
        completed++;lines.push(`${description(result)} · 已输出`);
      } catch(error) {failed++;lines.push(`A${result.source} → B${result.target}：${error.message}`);}
      $("multiResults").textContent=lines.join("\n");
    }
    $("multiResults").textContent=lines.join("\n");
    $("multiSummary").textContent=`本次 ${results.length} 组配对：已输出 ${completed} 组，未输出 ${failed} 组。`;
    clearPending();
    api.setStatus(`已生成 ${completed} 个人物图层`,failed||results.some(r=>r.lowConfidence)?"warning":"success",failed?`${failed} 组未输出，详见人物配对结果`:"原图层和 AI 图层保持不变");
  }
  async function run(confirmLow=false) {
    if(api.state.busy) return;
    try {
      const selected=pairs(),settings=options(),signature=JSON.stringify([selected,settings]);
      busy(true);api.setStatus("正在核对输入图层","working");
      const layers=await verifyInputs();
      let results;
      if(confirmLow) {
        if(!pending||pending.signature!==signature) throw new Error("配对或选项已改变，请重新点击人物自动对齐。");
        results=pending.results;
      } else {
        clearPending();api.setStatus("正在按指定人物配对计算","working");
        const data=await post("/multi/align",{session:scan.session,strategy:"operator",pairs:selected,priority:settings.priority,mode:settings.mode});
        results=data.results;$("multiResults").textContent=results.map(description).join("\n");
        if(results.some(r=>r.ok&&r.lowConfidence)) {
          pending={signature,results};$("multiConfirmButton").classList.remove("multi-hidden");
          api.setStatus("部分人物置信度较低","warning","请核对头像和对应关系，确认后可继续输出；不会自动改配对。");
          return;
        }
      }
      if(!results.some(r=>r.ok)) {api.setStatus("所选配对均未能稳定对齐","warning","详见人物配对结果；请检查头像或切换对齐优先级。");return;}
      await output(results,layers,settings);
    } catch(error) {api.setStatus("多人对齐未完成","error",error.message||String(error));}
    finally {busy(false);}
  }
  $("personCountSelect").addEventListener("change",()=>{
    if(api.state.busy) {$("personCountSelect").value=String(previousCount);return;}
    previousCount=count();invalidate();
    $("multiSection").classList.toggle("multi-hidden",!enabled());
    if(enabled()) layersChanged();
    else api.setStatus("一人模式","", "使用原单人对齐流程");
  });
  $("multiDetectButton").addEventListener("click",detect);
  $("multiConfirmButton").addEventListener("click",()=>run(true));
  for(const id of ["prioritySelect","modeSelect","qualitySelect","opacityInput","multiOutputSelect"]) $(id).addEventListener("change",clearPending);
  return {enabled,run,layersChanged,reset:invalidate};
}
module.exports={createController};
