function encodeMulaw(sample){
  // ITU-T G.711 mu-law encoder, matching the decoder table used for receive.
  let value=sample;
  const sign=value<0?0x80:0;
  if(value<0)value=-value;
  if(value>32635)value=32635;
  value+=132;
  let exponent=7;
  for(let mask=0x4000;(value&mask)===0&&exponent>0;mask>>=1)exponent--;
  const mantissa=(value>>(exponent+3))&0x0F;
  return (~(sign|(exponent<<4)|mantissa))&0xFF;
}
class RadioPCM extends AudioWorkletProcessor {
  constructor() {
    super();this.tx=false;this.listen=false;this.acc=0;this.prev=0;
    this.capture=new Int16Array(320);this.used=0;
    this.codec='pcm';this.rxRate=32000;this.mode='smooth';this.baseTargetMs=140;this.maxTargetMs=380;this.targetMs=this.baseTargetMs;
    this.underruns=0;this.skippedMs=0;this.smoothSamples=0;this.reportSamples=0;
    this.mulaw=new Int16Array(256);
    for(let i=0;i<256;i++){const u=(~i)&255,t=(((u&15)<<3)+132)<<((u>>4)&7);this.mulaw[i]=(u&128)?132-t:t-132;}
    this.resetMetrics();
    this.clear();
    this.port.onmessage=({data})=>{
      if(data.type==='tx'){this.tx=data.active;this.used=0;this.acc=0;}
      if(data.type==='listen'){this.listen=data.active;this.resetMetrics();this.clear();}
      if(data.type==='format'){this.codec=data.codec==='mulaw'?'mulaw':'pcm';this.rxRate=data.rate===16000?16000:32000;this.resetMetrics();this.clear();}
      if(data.type==='mode'){this.mode=data.mode==='realtime'?'realtime':'smooth';this.baseTargetMs=this.mode==='smooth'?140:60;this.maxTargetMs=this.mode==='smooth'?380:170;this.targetMs=this.baseTargetMs;this.catchUp(true);}
      if(data.type==='end'){this.ended=true;}
      if(data.type==='rx'&&this.listen){
        let pcm;
        if(this.codec==='mulaw'){const bytes=new Uint8Array(data.pcm);pcm=new Int16Array(bytes.length);for(let i=0;i<bytes.length;i++)pcm[i]=this.mulaw[bytes[i]];}
        else pcm=new Int16Array(data.pcm);
        if(pcm.length){
          let energy=0,peak=0;
          for(let i=0;i<pcm.length;i++){const sample=pcm[i]/32768;energy+=sample*sample;const abs=Math.abs(sample);if(abs>peak)peak=abs;}
          this.rxPackets++;this.rxSamples+=pcm.length;this.levelEnergy+=energy;this.levelSamples+=pcm.length;this.levelPeak=Math.max(this.levelPeak,peak);
          this.queue.push(pcm);this.queued+=pcm.length;this.ended=false;this.catchUp();
        }
      }
    };
  }
  resetMetrics(){
    this.rxPackets=0;this.rxSamples=0;this.playedSamples=0;
    this.levelEnergy=0;this.levelSamples=0;this.levelPeak=0;
  }
  clear(){this.queue=[];this.queued=0;this.position=0;this.phase=0;this.left=0;this.right=0;this.playing=false;this.ended=false;this.gain=0;this.lastOutput=0;this.smoothSamples=0;this.lastTrimPlayed=0;this.targetMs=this.baseTargetMs;}
  next(){
    if(!this.queue.length)return null;
    const value=this.queue[0][this.position++]/32768;this.queued--;
    if(this.position===this.queue[0].length){this.queue.shift();this.position=0;}
    return value;
  }
  catchUp(force=false){
    // Trimming drops the oldest queued audio, so it must stay rare and small:
    // the head of a burst is usually the beginning of the next utterance, and a
    // hard trim there is exactly what listeners report as "fast forward".
    // The ceiling follows the adapted target instead of a fixed 240 ms so a
    // larger jitter cushion is not trimmed back below its own target.
    const smooth=this.mode==='smooth';
    const ceiling=force?this.targetMs:(smooth?Math.max(280,this.targetMs+140):Math.max(140,this.targetMs+70));
    const limit=this.rxRate*ceiling/1000;
    if(this.queued<=limit)return;
    const keep=Math.ceil(this.rxRate*ceiling/1000);
    const hard=this.queued>this.rxRate*(ceiling+200)/1000;
    if(!force&&!hard&&this.playedSamples-this.lastTrimPlayed<this.rxRate*.1)return;
    let remove=this.queued-keep;
    if(!force&&!hard)remove=Math.min(remove,Math.ceil(this.rxRate*.02));
    this.skippedMs+=remove*1000/this.rxRate;
    while(remove>0&&this.queue.length){
      const count=Math.min(remove,this.queue[0].length-this.position);
      this.position+=count;this.queued-=count;remove-=count;
      if(this.position===this.queue[0].length){this.queue.shift();this.position=0;}
    }
    this.lastTrimPlayed=this.playedSamples;
    // Keep playing through a backlog trim: restarting would mute 80 ms again
    // and add a fade-in click on every catch-up.
    if(!this.playing){this.phase=0;this.gain=0;}
  }
  process(inputs,outputs){
    const input=inputs[0]?.[0];
    // Uplink: 16 kHz G.711 mu-law, 20 ms per packet (320 bytes). That is a
    // quarter of the old 32 kHz PCM traffic, which is what saturated phone
    // uplinks during PTT and knocked the receive stream over.
    if(this.tx&&input)for(const value of input){
      this.acc+=16000;
      while(this.acc>=sampleRate){
        this.acc-=sampleRate;const fraction=1-this.acc/16000;
        const interpolated=this.prev+(value-this.prev)*fraction;
        this.capture[this.used++]=Math.round(Math.max(-1,Math.min(1,interpolated))*32767);
        if(this.used===320){
          const line=new Uint8Array(320);
          for(let i=0;i<320;i++)line[i]=encodeMulaw(this.capture[i]);
          this.port.postMessage({type:'pcm',pcm:line.buffer,codec:'mulaw',rate:16000},[line.buffer]);
          this.capture=new Int16Array(320);this.used=0;
        }
      }
      this.prev=value;
    }
    const output=outputs[0]?.[0];
    // Keep the adapted jitter cushion across transmissions: resetting it at
    // every audio_end made each new sentence start at the smallest buffer again.
    if(output&&this.ended&&!this.playing&&!this.queued)this.smoothSamples=0;
    if(output)for(let i=0;i<output.length;i++){
      if(!this.playing&&(this.queued>=this.rxRate*this.targetMs/1000||(this.ended&&this.queued>=this.rxRate*.005))){this.left=this.next();const right=this.next();this.right=right===null?this.left:right;this.playing=true;this.phase=0;this.gain=0;}
      if(!this.playing){this.lastOutput*=.98;output[i]=Math.abs(this.lastOutput)<.00001?0:this.lastOutput;continue;}
      this.gain=Math.min(1,this.gain+1/(sampleRate*.002));
      output[i]=(this.left+(this.right-this.left)*this.phase)*this.gain;this.lastOutput=output[i];this.playedSamples++;
      this.phase+=this.rxRate/sampleRate;
      while(this.phase>=1&&this.playing){
        this.phase-=1;this.left=this.right;const n=this.next();
        if(n===null){this.playing=false;if(!this.ended){this.underruns++;this.targetMs=Math.min(this.maxTargetMs,this.targetMs+30);this.smoothSamples=0;}}
        else this.right=n;
      }
      if(this.playing){this.smoothSamples++;if(this.smoothSamples>sampleRate*4&&this.targetMs>this.baseTargetMs){this.targetMs=Math.max(this.baseTargetMs,this.targetMs-10);this.smoothSamples=0;}}
    }
    if(output){this.reportSamples+=output.length;if(this.reportSamples>=sampleRate/2){
      const rms=this.levelSamples?Math.sqrt(this.levelEnergy/this.levelSamples):0;
      const db=rms>0?Math.max(-60,Math.round(20*Math.log10(rms))):-60;
      this.reportSamples=0;
      this.port.postMessage({type:'buffer',ms:Math.round(this.queued*1000/this.rxRate),targetMs:this.targetMs,underruns:this.underruns,skippedMs:Math.round(this.skippedMs),rxPackets:this.rxPackets,rxMs:Math.round(this.rxSamples*1000/this.rxRate),playedMs:Math.round(this.playedSamples*1000/sampleRate),levelDb:db,levelPercent:Math.max(0,Math.min(100,Math.round((db+60)*100/60))),peakPercent:Math.round(this.levelPeak*100)});
      this.levelEnergy=0;this.levelSamples=0;this.levelPeak=0;
    }}
    return true;
  }
}
registerProcessor('radio-pcm',RadioPCM);