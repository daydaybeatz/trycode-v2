"""Run with Python Playwright and Chromium from the repo root.

Install with 'python -m pip install playwright' and 'python -m playwright install chromium'.
Optionally point CHROMIUM at a local browser and FENGARI at a local fengari-web.js.
All edits and localStorage writes run in a disposable browser context.
"""
import os
from pathlib import Path
from playwright.sync_api import sync_playwright

source = (Path(__file__).resolve().parents[1] / "index.html").read_text(encoding="utf-8")
# Expose internals only in the in-memory test copy.
source = source.replace("return {setLua,loadEditor,rerun,", """return {
  cell:(x,y)=>mget(x,y,0,0),sleeping:()=>waitingForPress&&!tickQueued,cached:()=>runtimeSpriteCache.size,profiling:()=>profilerEnabled,
  inspectKeys:()=>inspectorObjects.map(o=>o.key),setLua,loadEditor,rerun,""")
source = source.replace("bootRuntimeIntoEditor();\nstartAutoBackupTimer();", """
bootRuntimeIntoEditor();
window.testApp={createFrameGate,getExampleProjects,flushMapSync,state,runtime,setView,markProjectClean,saveAutoBackupSnapshot,loadAutoBackup,
  beginMapStroke,finishMapStroke,paintMapPoint,paintMapRect,mapHistory,scheduleProjectSync,
  drawMapEditor,visibleAnimations,highlightLuaLine,buildExportHTMLDocument,buildExportRuntimeSource,
  getProjectLua,mapResolvedLuaLine};
""")

with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM") or None)
    page = browser.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.route("http://localhost/", lambda route: route.fulfill(body=source, content_type="text/html"))
    page.route("https://fonts.googleapis.com/**", lambda route: route.fulfill(body="", content_type="text/css"))
    if os.getenv("FENGARI"):
        page.route("**/fengari-web.js", lambda route: route.fulfill(
            path=os.environ["FENGARI"], content_type="application/javascript",
            headers={"Access-Control-Allow-Origin": "*"}))
    page.goto("http://localhost/")
    page.wait_for_function("window.fengari && window.testApp && testApp.state.activeView==='code'")
    page.wait_for_timeout(100)
    editor = page.locator("#codeEditor")
    editor.fill("-- line\n" * 400 + "x=1")
    editor.press("Control+End")
    editor.press("Enter")
    editor.press("y")
    assert editor.input_value().endswith("x=1\ny")
    assert editor.evaluate("ed=>ed.selectionStart===ed.value.length")
    page.evaluate(r"""async () => {
      const t=testApp, s=t.state, r=t.runtime, p=s.appProject;
      const $=id=>document.getElementById(id), ed=$('codeEditor');
      const check=(ok,msg)=>{if(!ok) throw Error(msg)};
      const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
      const change=code=>{ed.value=code; ed.dispatchEvent(new Event('input',{bubbles:true}))};
      for(const code of ['a=1\n-- abc\nprint(3)','a=1\nb=2\n-- abc\nprint(3)','-- z\nprint(3)','', 'a=5']){
        change(code);
        const lines=code.split('\n');
        const nodes=$('codeHighlightInner').children, nums=$('codeLineNumbers').firstElementChild.children;
        check(nodes.length===lines.length && nums.length===lines.length,'row count');
        lines.forEach((line,i)=>{
          const ref=document.createElement('div');ref.innerHTML=t.highlightLuaLine(line);
          check(nodes[i].innerHTML===ref.innerHTML,'highlight');
          check(nums[i].textContent===String(i+1) && nums[i].classList.contains('commentLine')===/^\s*--/.test(line),'gutter');
        });
      }
      s.hasSaved=true;s.currentProjectName='test';t.markProjectClean();
      change('a=7');check($('projectRibbon').textContent.endsWith('*'),'dirty');
      change('a=5');await wait(480);check(!$('projectRibbon').textContent.endsWith('*'),'clean');
      check(await t.saveAutoBackupSnapshot(),'backup');
      const stamp=t.loadAutoBackup().t;
      await wait(15);await t.saveAutoBackupSnapshot();
      check(t.loadAutoBackup().t===stamp,'duplicate backup');
      p.codeFiles.push({name:'part.lua',content:'a=1'});
      change('include("part.lua")\nx=1');
      check(t.mapResolvedLuaLine(2).fileIndex===1,'include mapping');
      p.codeFiles[1].content+='\na=2';
      check(t.mapResolvedLuaLine(3).line===2,'mapping refresh');

      t.setView('map');
      const layer=p.maps[0].layers[0];
      t.beginMapStroke();t.paintMapPoint(1,1,2);t.paintMapPoint(2,1,3);t.finishMapStroke();
      check(t.mapHistory.undo.at(-1).rows.size===1,'row history');
      $('mapUndoBtn').click();check(layer.data[1][1]===0,'undo');
      t.beginMapStroke();t.paintMapPoint(1,1,0);t.finishMapStroke();
      $('mapRedoBtn').click();check(layer.data[1][2]===3,'redo after no-op');
      $('addLayerBtn').click();const n=p.maps[0].layers.length;
      $('mapUndoBtn').click();check(p.maps[0].layers.length===n-1,'undo layer');
      $('mapRedoBtn').click();check(p.maps[0].layers.length===n,'redo layer');
      s.currentLayerIndex=0;s.selectedTileId=4;
      t.beginMapStroke();t.paintMapRect({tx:0,ty:0},{tx:3,ty:3},true);t.finishMapStroke();
      $('mapUndoBtn').click();check(p.maps[0].layers[0].data[1][1]===2,'undo rectangle');
      $('mapRedoBtn').click();check(p.maps[0].layers[0].data[1][1]===4,'redo rectangle');

      p.spriteFolders[0].frames[0].pixels.forEach(row=>row.fill(3));
      r.syncProject(p);
      t.setView('code');
      change('function _draw() cls(0) pal(3,4) spr("0a",0,0) pal() spr("0a",30,0) end');
      t.setView('runtime');$('runtimeStartPlayBtn').click();
      await wait(300);
      const pixel=(x,y=2)=>Array.from($('screen').getContext('2d').getImageData(x,y,1,1).data).join();
      check(pixel(2)==='171,82,54,255' && pixel(32)==='0,135,81,255','preview palette');
      check(r.cached()===2,'sprite cache reuse');
      for(const hz of [30,60,90,120,144]){
        const due=t.createFrameGate();
        let calls=0;
        for(let i=0;i<hz*10;i++) if(due(i*1000/hz)) calls++;
        check(calls===10*Math.min(hz,60),'pacing '+hz+' Hz: '+calls);
      }
      t.beginMapStroke();t.paintMapPoint(1,1,7);t.finishMapStroke();
      t.scheduleProjectSync();t.flushMapSync();
      check(r.cell(1,1)===7 && r.cached()===2,'incremental tile patch');
      p.spriteFolders[0].frames[0].pixels[2][2]=8;
      r.patchAsset('sprite');
      await wait(120);check(pixel(32)==='255,0,77,255','sprite patch');
      p.spriteFolders[0].frames[0].pixels[2][2]=3;
      r.patchAsset('sprite');
      await wait(120);check(pixel(32)==='0,135,81,255','sprite restore');
      $('runtimeVarsBtn').click();check(!r.profiling(),'profiling default');
      $('runtimeProfileBtn').click();check(r.profiling(),'profile start');
      await wait(100);$('runtimeProfileBtn').click();check(!r.profiling(),'profile stop');
      $('runtimeVarsCloseBtn').click();
      r.setInspectorEnabled(true);await wait(100);
      const key=r.inspectKeys().find(k=>k.includes('spr'));
      check(key?.includes(':src:'),'source keys');
      r.setInspectorEnabled(false);
      p.runtimeLayout.overrides={[key]:{x:80}};r.syncProject(p);
      await wait(100);check(pixel(82)==='171,82,54,255','saved layout');
      check(!s.lastRunError,s.lastRunError);
      t.setView('code');change('function _draw() cls(3) end');await wait(400);
      check(pixel(82)==='171,82,54,255','defer rebuild');
      t.setView('runtime');$('runtimeStartPlayBtn').click();await wait(150);
      check(pixel(82)==='0,135,81,255','resume latest code');

      // Draw the same cropped map area before/after mset, with and without a
      // palette remap. Adjacent tiles outside the crop must remain hidden.
      t.setView('code');
      p.runtimeLayout.overrides={};
      Object.assign(p.project,{tile_w:8,tile_h:8,map_w:24,map_h:16});
      p.maps[0].layers=[{visible:true,name:'Ground',data:Array.from({length:16},()=>Array(24).fill(1))}];
      p.tileDefs[1]={source:'0a',bgEnabled:false,flags:{}};
      p.tileDefs[2]={source:'',bg:'#ff004d',flags:{}};
      window.mapTestCode=`function _draw()
        cls(0)
        mset(3,2,1)
        pmap(0,3,2,0,0,9,8,0,0)
        mset(3,2,2)
        pmap(0,3,2,80,0,9,8,0,0)
        pal(3,4)
        pmap(0,3,2,160,0,9,8,0,0)
        pal()
        pmap(0,3,2,240,0,9,8,0,0)
        pal(3,4) spr("0a",0,80) pal() spr("0a",30,80)
        circ(60,90,8,3)
        pal(3,4) circ(80,90,8,3) pal()
        clip(100,70,20,40) circ(100,90,8,3) clip()
        circfill(130,90,8,3)
      end`;
      r.syncProject(p);
      change(window.mapTestCode);
      t.setView('runtime');$('runtimeStartPlayBtn').click();await wait(250);
      check(!s.lastRunError,s.lastRunError);
      check(pixel(2)==='0,135,81,255' && pixel(82)==='255,0,77,255','map invalidation');
      check(pixel(70)===pixel(2) && pixel(74)==='0,0,0,255','partial map crop');
      check(pixel(170)==='171,82,54,255' && pixel(250)===pixel(2),'map palette reset');
      check(pixel(60,82)===pixel(2) && pixel(80,82)===pixel(170),'circle palette');
      check(pixel(92,90)===pixel(74) && pixel(108,90)===pixel(2),'circle clipping');
      check(pixel(122,90)===pixel(2) && pixel(138,90)===pixel(2),'inclusive fill span');
    }""")
    # Launch an actual exported document in an isolated page.
    exported = page.evaluate("""async () => {
      const t=testApp;
      const lua=window.mapTestCode;
      const js=t.buildExportRuntimeSource(JSON.stringify(t.state.appProject),JSON.stringify(lua));
      const lib=await (await fetch(document.querySelector('script[src*="fengari-web"]').src)).text();
      return t.buildExportHTMLDocument(lib,js);
    }""")
    game = browser.new_page()
    game.on("pageerror", lambda exc: errors.append(str(exc)))
    game.route("http://localhost/game", lambda route: route.fulfill(body=exported, content_type="text/html"))
    game.route("https://fonts.googleapis.com/**", lambda route: route.fulfill(body="", content_type="text/css"))
    game.goto("http://localhost/game")
    game.locator("#startBtn").click()
    game.wait_for_function("""() => {
      const ctx=document.getElementById('c').getContext('2d');
      const pixel=(x,y=2)=>Array.from(ctx.getImageData(x,y,1,1).data).join();
      return pixel(2,82)==='171,82,54,255' && pixel(32,82)==='0,135,81,255' &&
        pixel(2)==='0,135,81,255' && pixel(82)==='255,0,77,255' &&
        pixel(70)===pixel(2) && pixel(74)==='0,0,0,255' &&
        pixel(170)==='171,82,54,255' && pixel(250)===pixel(2) &&
        pixel(60,82)===pixel(2) && pixel(80,82)===pixel(170) &&
        pixel(92,90)===pixel(74) && pixel(108,90)===pixel(2) &&
        pixel(122,90)===pixel(2) && pixel(138,90)===pixel(2);
    }""",timeout=6000)
    assert not game.locator("#err").text_content()
    assert not errors, errors
    game.close()
    page.evaluate("""()=>{let t=testApp;t.getExampleProjects().find(e=>e.id==='delver').loader()}""")
    page.wait_for_timeout(650)
    page.evaluate("""()=>{let t=testApp;t.setView('runtime');document.getElementById('runtimeStartPlayBtn').click()}""")
    page.wait_for_function("testApp.runtime.sleeping()")
    title = page.evaluate("document.querySelector('#screen').toDataURL()")
    page.keyboard.press("z")
    page.wait_for_function("testApp.runtime.sleeping()")
    assert title != page.evaluate("document.querySelector('#screen').toDataURL()")
    trip = r"""
-- Deterministic playthrough using real movement, stairs, damage and scoring.
_init()
math.randomseed(7033)
role=2
begin()
local function route(goal)
  local queue,prev={p.k},{[p.k]=true}
  for _,k in ipairs(queue) do
    if k==goal then break end
    for d=1,4 do
      local q=shift(k,d,1)
      if f.open[q] and not prev[q] then
        prev[q]=k
        table.insert(queue,q)
      end
    end
  end
  assert(prev[goal],"unreachable stairs")
  local k=goal
  while prev[k]~=p.k do k=prev[k] end
  for d=1,4 do if shift(p.k,d,1)==k then return d end end
end
local reached={}
for step=1,900 do
  if mode~="play" then break end
  reached[(returning and "u" or "d")..depth]=true
  local d=route(returning and 17 or 153)
  for i=1,4 do if enemy(shift(p.k,i,1)) then d=i break end end
  while p.dir~=d do act(3) end
  if p.hp<12 and p.pots>0 then act(8)
  elseif p.hp<13 and p.mp>=4 then spell=3 act(6)
  elseif target(6) and target(6).hp>p.atk and p.mp>=2 then spell=1 act(6)
  else act(2) end
end
assert(mode=="won",mode.." floor "..depth.." score "..p.score)
for i=1,10 do assert(reached["d"..i] and reached["u"..i]) end
local high=p.score
begin()
p.hp=1
f.mobs={}
spawn(shift(p.k,p.dir,1),3)
respond()
assert(mode=="dead")
_init()
assert(book.s1==high and book.s2==0 and book.g1:find("Ogre") and book.g2:find("Escaped"),"score reload")
"""
    page.evaluate(r"""trip=>{
      const t=testApp;
      window.mapTestCode=t.getProjectLua()+"\n"+trip;
      t.runtime.rerun(mapTestCode);
    }""", trip)
    assert not page.evaluate("testApp.state.lastRunError"), page.evaluate("testApp.state.lastRunError")
    assert page.evaluate("Object.values(localStorage).some(v=>v.includes('Escaped') && v.includes('Ogre'))")
    exported = page.evaluate("""async () => {
      const t=testApp;
      const lua=window.mapTestCode;
      const js=t.buildExportRuntimeSource(JSON.stringify(t.state.appProject),JSON.stringify(lua));
      const lib=await (await fetch(document.querySelector('script[src*="fengari-web"]').src)).text();
      return t.buildExportHTMLDocument(lib,js);
    }""")
    game = browser.new_page()
    game.on("pageerror", lambda exc: errors.append(str(exc)))
    game.route("http://localhost/game", lambda route: route.fulfill(body=exported, content_type="text/html"))
    game.route("https://fonts.googleapis.com/**", lambda route: route.fulfill(body="", content_type="text/css"))
    game.goto("http://localhost/game")
    game.locator("#startBtn").click()
    game.wait_for_timeout(400)
    assert not game.locator("#err").text_content(), game.locator("#err").text_content()
    assert game.evaluate("Object.values(localStorage).some(v=>v.includes('Escaped') && v.includes('Ogre'))")
    assert not errors, errors
    browser.close()
    print("Editor, recovery, map history, playback, Inspector, frame pacing, Delver round trip, saves and HTML export passed.")
