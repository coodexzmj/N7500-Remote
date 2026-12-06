const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const path=require('node:path');
const source=fs.readFileSync(path.join(__dirname,'static/pcm-worklet.js'),'utf8');
for(const rate of [32000,48000]){
  let Processor,received=[];
  class Base { constructor(){this.port={onmessage:null,postMessage:data=>received.push(data)};} }
  vm.runInNewContext(source,{sampleRate:rate,AudioWorkletProcessor:Base,Int16Array,Math,registerProcessor:(name,klass)=>Processor=klass});
  const processor=new Processor();
  processor.port.onmessage({data:{type:'tx',active:true}});
  for(let i=0;i<rate/128;i++)processor.process([[new Float32Array(128).fill(.5)]],[[new Float32Array(128)]]);
  const captured=()=>received.filter(m=>m.type==='pcm');
  const total=captured().reduce((n,m)=>n+new Int16Array(m.pcm).length,0);
  assert(Math.abs(total-32000)<640,'capture must resample to 32kHz');
  assert(captured().every(m=>m.pcm.byteLength===1280),'each TX packet is 20ms');
  const count=captured().length;
  processor.port.onmessage({data:{type:'tx',active:false}});
  processor.process([[new Float32Array(128)]],[[new Float32Array(128)]]);
  assert.equal(captured().length,count,'release stops microphone packets');
  processor.port.onmessage({data:{type:'listen',active:true}});
  processor.port.onmessage({data:{type:'rx',pcm:new Int16Array(3200).fill(16384).buffer}});
  let output=new Float32Array(128);processor.process([],[[output]]);
  assert(output.some(v=>v>.4),'RX must reach output when enabled');
  processor.port.onmessage({data:{type:'listen',active:false}});
  output=new Float32Array(128);processor.process([],[[output]]);
  assert(output.every(v=>v===0),'mute must clear playback queue');

  const jitter=new Processor();jitter.port.onmessage({data:{type:'listen',active:true}});
  jitter.port.onmessage({data:{type:'rx',pcm:new Int16Array(32000).fill(10000).buffer}});
  assert.equal(jitter.queued,2560,'a one-second burst keeps the latest 80ms instead of clearing all audio');
  assert.equal(jitter.skippedMs,920);
  jitter.port.onmessage({data:{type:'mode',mode:'realtime'}});
  assert.equal(jitter.queued,1280,'changing to low latency immediately catches up to 40ms');
  for(let i=0;i<rate/128;i++)jitter.process([],[[new Float32Array(128)]]);
  assert(jitter.underruns>=1,'network starvation must be counted');
  assert(jitter.targetMs>40&&jitter.targetMs<=80,'realtime buffer adapts within its bound');
  const under=jitter.underruns;
  jitter.port.onmessage({data:{type:'format',codec:'mulaw',rate:16000}});
  assert.equal(jitter.mulaw[255],0);assert.equal(jitter.mulaw[128],32124);assert.equal(jitter.mulaw[0],-32124);
  jitter.port.onmessage({data:{type:'rx',pcm:new Uint8Array(160).fill(128).buffer}});
  jitter.port.onmessage({data:{type:'end'}});
  output=new Float32Array(128);jitter.process([],[[output]]);
  assert(output.some(v=>v>.5),'short 10ms voice bursts play after the end marker, below the prebuffer target');
  for(let i=0;i<20;i++)jitter.process([],[[new Float32Array(128)]]);
  assert.equal(jitter.underruns,under,'normal speech ending is not counted as a network underrun');

  const duplex=new Processor();received=[];
  duplex.port.onmessage({data:{type:'format',codec:'mulaw',rate:16000}});
  duplex.port.onmessage({data:{type:'tx',active:true}});
  for(let i=0;i<rate/128;i++)duplex.process([[new Float32Array(128).fill(.2)]],[[new Float32Array(128)]]);
  assert(Math.abs(received.filter(m=>m.type==='pcm').reduce((n,m)=>n+m.pcm.byteLength/2,0)-32000)<640,'16kHz listening must not change 32kHz PTT capture');
}
{
  let Processor,received=[];
  class Base { constructor(){this.port={onmessage:null,postMessage:data=>received.push(data)};} }
  vm.runInNewContext(source,{sampleRate:32000,AudioWorkletProcessor:Base,Int16Array,Math,registerProcessor:(name,klass)=>Processor=klass});
  const processor=new Processor();
  processor.port.onmessage({data:{type:'listen',active:true}});
  processor.port.onmessage({data:{type:'rx',pcm:new Int16Array(3200).fill(16384).buffer}});
  for(let i=0;i<130;i++)processor.process([],[[new Float32Array(128)]]);
  const stats=received.find(m=>m.type==='buffer');
  assert(stats,'worklet must report playback diagnostics twice per second');
  assert.equal(stats.rxPackets,1);
  assert.equal(stats.rxMs,100);
  assert(stats.playedMs>=95&&stats.playedMs<=101,'received audio must report actual playback progress');
  assert.equal(stats.levelDb,-6);
  assert.equal(stats.levelPercent,90);
  assert.equal(stats.peakPercent,50);
}
const html=fs.readFileSync(path.join(__dirname,'static/index.html'),'utf8');
const uiScripts=[...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(match=>match[1]);
for(const script of uiScripts)new vm.Script(script);
const uiScript=uiScripts[0],tabScript=uiScripts[1];
const pressBlock=uiScript.slice(uiScript.indexOf('async function press'),uiScript.indexOf("$('ptt').onpointerdown"));
const setupBlock=uiScript.slice(uiScript.indexOf('async function setupAudio'),uiScript.indexOf('async function startListening'));
assert.match(uiScript,/awaitingCapture/,'first-PTT capture guard must be present');
assert.match(pressBlock,/setAudioSessionType\('play-and-record'\)/,'first PTT must select play-and-record');
assert.ok(pressBlock.indexOf('await mediaDevices.getUserMedia')<pressBlock.indexOf('await setupAudio({capture:true})'), 'microphone permission must complete before capture setup');
assert.match(pressBlock,/stream\.getTracks\(\).forEach\(t=>t\.stop\(\)\)/,'an early release must stop a late microphone stream');
assert.match(setupBlock,/if\(capture\)pauseIOSMediaPlaybackForCapture\(\);[\s\S]*?else prepareIOSMediaPlayback\(\)\.catch/,'capture setup must not start playback media');
assert.match(uiScript,/function scheduleRecordingToBottom\(\)[\s\S]*?requestAnimationFrame\(\(\)=>requestAnimationFrame\(scrollRecordingToBottom\)\)/,'recording tab must schedule a post-layout scroll');
assert.match(tabScript,/if \(name === 'recording'\) scheduleRecordingToBottom\(\)/,'entering the recording tab must scroll to the latest recording');
assert.doesNotMatch(html, /recordingFilter|data-recording-filter|recordingrow|recording-toolbar|recording-refresh/, 'recording filters, filter counters and manual refresh UI must stay removed');
assert.match(html, /id="channelDelete"[^>]*>删除设备信道<\/button>/, 'channel deletion must remain available as a device operation');
assert.match(html, /id="tune"[^>]*>修改频率并切换<\/button>/, 'combined channel controls must use the simplified action name');
assert.doesNotMatch(html, /从网页删除|网页列表|已移除|恢复显示|主工作信道：|下方组合写入会修改|安全边界：/, 'legacy channel visibility and safety-boundary copy must stay removed');
assert.doesNotMatch(html, /class="header-status"|\.header-status/, 'the former topbar status row and its styles must stay removed');
assert.match(html, /<article class="card status-hero">[\s\S]*?id="headerServer"[\s\S]*?id="headerTx"[\s\S]*?id="headerListen"/, 'Live radio must contain online, transmit and listening statuses in order');
assert.match(html, /id="headerListen"><span class="dot"><\/span><span>收听关闭<\/span>/, 'listening status must start with an explicit off label');
assert.match(uiScript, /function setHeaderListen[\s\S]*?setPill\('headerListen'/, 'listening status must use the existing pill renderer');
assert.ok(uiScript.indexOf('function setHeaderListen') < uiScript.indexOf('setHeaderListen(true)'), 'the listening status helper must be defined before its first source call');
assert.doesNotMatch(uiScript, /\/api\/channels\/visibility|hidden_channels|channel-restore/, 'legacy channel visibility API and state must stay removed');
assert.match(uiScript, /send\(\{type:'clear_channel',channel:channelId,confirm:true\}\)/, 'channel deletion must send the confirmed device clear command');
assert.doesNotMatch(html, /id="refresh"|id="record"/, 'manual recording refresh and auto-record checkbox IDs must stay removed');
assert.ok(!html.includes('RX 电台接收在左，TX 远程讲话在右。每条录音在通话结束或约 5 分钟分段后出现，时间按本机时区显示。'), 'old receive/transmit guidance text must stay removed');
assert.ok(!html.includes('录音保存在 N1，断电或电脑关机不会影响已完成的文件。默认总空间约 2 GB，超额会删除较早的记录。'), 'old recording storage explanation must stay removed');
assert.match(uiScript, /const RECORDING_INITIAL_LIMIT=30,RECORDING_LOAD_STEP=20/,'recording page must keep 30 initial and 20 incremental items');
assert.match(uiScript, /ws\.onopen=\(\)=>\{[\s\S]*?loadFiles\(\);[\s\S]*?\};/, 'recording list must load when the control connection opens');
assert.ok(!uiScript.split('\n').some(line=>line.includes('setInterval')&&(line.includes('loadFiles')||line.includes('/recordings'))), 'recordings must not be polled on a timer');
const recordingRefreshCallLines=uiScript.split('\n').map(line=>line.trim()).filter(line=>line.includes('scheduleRecordingRefresh')&&!line.startsWith('function ')&&!line.includes('recordingRefreshPending'));
assert.deepEqual(recordingRefreshCallLines,[
  "else if(data.type==='audio_end'){node.port.postMessage({type:'end'});scheduleRecordingRefresh();}",
  'if(recordingWasReceiving&&!receiving)scheduleRecordingRefresh();',
  'if(recordingWasTransmitting&&!transmitting)scheduleRecordingRefresh();',
  'if(!active){held=false;cleanupMic();if(wasActive)scheduleRecordingRefresh();}'
], 'recording refresh may only be triggered after RX or TX completes');
const recordingBubbleBlock=uiScript.slice(uiScript.indexOf('function createRecordingMessage'),uiScript.indexOf('function ensureRecordingDay'));
const recordingPlayBlock=uiScript.slice(uiScript.indexOf('function startRecordingPlayback'),uiScript.indexOf('function createRecordingMessage'));
assert.match(html, /\.voice-play\{/, 'recording bubbles must style a lightweight play button');
assert.ok(recordingBubbleBlock.includes('play.onclick=()=>startRecordingPlayback(meta,row)'), 'each recording bubble must defer audio loading to a play tap');
assert.ok(!recordingBubbleBlock.includes("createElement('audio')")&&!recordingBubbleBlock.includes('audio.src='), 'recording bubbles must not create audio elements or download WAV files before play');
assert.match(recordingPlayBlock, /audio\.preload='auto';audio\.src=recordingUrl\(meta\.name\)/, 'audio source must be assigned only when playback is requested');
assert.match(recordingPlayBlock, /addEventListener\('play'[\s\S]*?activeRecordingAudio!==audio[\s\S]*?pause\(\)/, 'starting one recording must pause the previous one');
assert.match(uiScript, /if\(!show\)for\(const audio of row\.querySelectorAll\('audio'\)\)if\(!audio\.paused\)audio\.pause\(\);/, 'pagination must still pause audio in hidden rows');
const localHtml=fs.readFileSync(path.join(__dirname,'static/local-webview.html'),'utf8');
assert.match(html, /id="voiceEffect" disabled>[\s\S]*?<option value="original">原声<\/option>[\s\S]*?<option value="deep">低沉<\/option>[\s\S]*?<option value="robot">机器人<\/option>[\s\S]*?<option value="high">高亢<\/option>[\s\S]*?<\/select>/, 'web PTT must expose original plus three voice effects');
assert.ok(pressBlock.indexOf("lockedVoiceEffect=$('voiceEffect').value")<pressBlock.indexOf('await mediaDevices.getUserMedia'), 'web PTT must lock the voice choice before microphone capture');
assert.ok(pressBlock.indexOf('await setupAudio({capture:true})')<pressBlock.indexOf('setupVoiceGraph(stream,lockedVoiceEffect)'), 'voice graph must start only after capture setup');
const voiceGraphBlock=uiScript.slice(uiScript.indexOf('function setupVoiceGraph'),uiScript.indexOf('function cleanupMic'));
assert.match(voiceGraphBlock, /tail\.connect\(lowpass\);lowpass\.connect\(node\)/, 'TX graph must end at the PCM worklet, never the receive output');
assert.doesNotMatch(voiceGraphBlock, /context\.destination|playbackGain|connectAudio/, 'web voice effects must not enter the receive playback path');
assert.match(voiceGraphBlock, /carrier\.gain\.value=\.62[\s\S]*?mod\.gain\.value=\.38/, 'web robot modulation must match the local APK effect');
assert.match(uiScript, /function cleanupVoiceEffect[\(][\s\S]*?robotOsc\.stop\(\)[\s\S]*?source=null;filter=null;/, 'releasing PTT must stop the robot oscillator and clear the TX graph');
assert.match(uiScript, /function updateVoiceControl[\(][\s\S]*?!s\.ready[\s\S]*?!s\.tx_enabled[\s\S]*?s\.remote_ptt[\s\S]*?r\.is_in_tx[\s\S]*?held[\s\S]*?starting[\s\S]*?awaitingCapture[\s\S]*?active/, 'voice choice must lock for connection, permission, PTT ownership, transmit and capture states');
assert.match(uiScript, /function cleanupMic\(\)\{cleanupVoiceEffect\(\);if\(mic\)mic\.getTracks\(\)\.forEach\(t=>t\.stop\(\)\);mic=null;\}/, 'microphone cleanup must tear down the voice graph before stopping tracks');
assert.match(localHtml, /<title>N1 本机操作页面<\/title>/, 'local APK page must remain standalone');
assert.match(localHtml, /<option value="original">原声<\/option><option value="deep">低沉<\/option><option value="robot">机器人<\/option><option value="high">高亢<\/option>/, 'local APK page must expose original plus three voice effects');
assert.match(localHtml, /carrier\.gain\.value=\.62[\s\S]*?mod\.gain\.value=\.38/, 'robot modulation must keep a positive carrier baseline');
assert.match(localHtml, /navigator\.webkitGetUserMedia/, 'local APK page must support legacy Chromium microphone capture');
assert.doesNotMatch(localHtml, /remote_ptu|pTTPlaceholder/, 'local APK page must not keep broken placeholder fields');
assert.doesNotMatch(localHtml, /AudioWorklet|=>/,'local APK page must not require AudioWorklet or arrow functions on Chromium 52');
assert.match(html, /id="tsLogin"[^>]*>生成 Tailscale 登录链接<\/button>/,'web Tailscale login button must stay visible');
assert.match(html, /id="tsOpenLogin"[^>]*>打开 Tailscale 登录页<\/button>/,'web Tailscale login-page fallback must stay visible');
assert.match(html, /id="tsServeBtn"[^>]*>启用 Tailscale 网页访问<\/button>/,'web Tailscale Serve button must stay visible');
assert.match(uiScript, /apiJSON\('\/api\/tailscale\/login'/,'web login button must reuse the existing Tailscale login API');
assert.match(uiScript, /apiJSON\('\/api\/tailscale\/serve'/,'web Serve button must reuse the existing Tailscale Serve API');
assert.match(uiScript, /tailscaleLoginUrl='';[\s\S]*?if\(ts\.online\)tailscaleLoginUrl='';[\s\S]*?else if\(ts\.login_url\)tailscaleLoginUrl=ts\.login_url;/,'pending Tailscale login URL must remain in page memory only');
console.log('PASS: 32/48kHz capture/playback, mu-law decoding, adaptive jitter buffer, backlog catch-up, short bursts, receive diagnostics, first-PTT iOS session guards, TX-only web voice effects, recording-tab latest scroll, single-page recording refresh policy, lazy recording playback, web Tailscale controls and UI syntax');
