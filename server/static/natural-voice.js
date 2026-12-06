/*
NaturalVoice: a small ES5 time-domain TD-PSOLA voice shifter.
It keeps the original waveform shape inside each glottal period, so consonants
and the speaker's timbre survive much better than FFT/vocoder processing.
*/
var NaturalVoice=(function(){
'use strict';

var removeDC=function(input){
  var n=input.length,i,sum=0,out=new Float32Array(n);
  for(i=0;i<n;i++)sum+=input[i];
  var mean=n?sum/n:0;
  for(i=0;i<n;i++)out[i]=input[i]-mean;
  return out;
};

var boxDownsample=function(input,sampleRate){
  var factor=Math.max(1,Math.round(sampleRate/8000)),n=input.length;
  if(factor===1)return input;
  var count=Math.floor(n/factor),out=new Float32Array(count),i,j,sum;
  for(i=0;i<count;i++){
    sum=0;
    for(j=0;j<factor;j++)sum+=input[i*factor+j];
    out[i]=sum/factor;
  }
  return out;
};

var median=function(values){
  var list=[],i;
  for(i=0;i<values.length;i++)if(values[i]>0)list.push(values[i]);
  if(!list.length)return 0;
  list.sort(function(a,b){return a-b;});
  var mid=list.length>>1;
  return list.length%2?list[mid]:(list[mid-1]+list[mid])/2;
};

var analyzeMarks=function(input,sampleRate){
  var clean=removeDC(input);
  var ds=boxDownsample(clean,sampleRate);
  var dsr=sampleRate/Math.max(1,Math.round(sampleRate/8000));
  var frameLen=Math.max(64,Math.round(.045*dsr));
  var hop=Math.max(16,Math.round(.010*dsr));
  var lagMin=Math.max(8,Math.round(dsr/400));
  var lagMax=Math.max(lagMin+8,Math.round(dsr/65));
  var cmpLen=Math.max(32,frameLen-lagMax);
  var frameCount=Math.max(0,Math.floor((ds.length-lagMax-cmpLen)/hop)+1);
  var vals=new Float32Array(frameCount);
  var periods=new Float32Array(frameCount);
  var rms=new Float32Array(frameCount);
  var voiced=new Uint8Array(frameCount);
  var f,start,lag,i,a,b,num,da,db,val,bestLag,bestVal,half,halfVal;
  var maxRms=0;

  var corrAt=function(startPos,lagValue){
    var sum=0,energyA=0,energyB=0,k,meanA=0,meanB=0;
    if(startPos<0||startPos+lagValue+cmpLen>ds.length)return 0;
    for(k=0;k<cmpLen;k++){
      meanA+=ds[startPos+k];meanB+=ds[startPos+lagValue+k];
    }
    meanA/=cmpLen;meanB/=cmpLen;
    for(k=0;k<cmpLen;k++){
      a=ds[startPos+k]-meanA;b=ds[startPos+lagValue+k]-meanB;
      sum+=a*b;energyA+=a*a;energyB+=b*b;
    }
    if(energyA<=1e-12||energyB<=1e-12)return 0;
    return sum/Math.sqrt(energyA*energyB);
  };

  for(f=0;f<frameCount;f++){
    start=f*hop;
    num=0;
    for(i=start;i<start+frameLen&&i<ds.length;i++)num+=ds[i]*ds[i];
    rms[f]=Math.sqrt(num/frameLen);
    if(rms[f]>maxRms)maxRms=rms[f];
    var lagVals=new Float32Array(lagMax+2),globalVal=-1,globalLag=0;
    for(lag=lagMin;lag<=lagMax;lag++){
      val=corrAt(start,lag);
      lagVals[lag]=val;
      if(val>globalVal){globalVal=val;globalLag=lag;}
    }
    bestLag=globalLag;bestVal=globalVal;
    for(lag=lagMin+1;lag<lagMax;lag++){
      if(lagVals[lag]>lagVals[lag-1]&&lagVals[lag]>=lagVals[lag+1]&&lagVals[lag]>=.82*globalVal){
        bestLag=lag;bestVal=lagVals[lag];break;
      }
    }
    half=Math.round(bestLag/2);
    if(half>lagMin&&half<lagMax&&lagVals[half]>=.93*bestVal){
      bestLag=half;bestVal=lagVals[half];
    }
    vals[f]=bestVal;
    periods[f]=bestVal>=.40?bestLag:0;
    voiced[f]=bestVal>=.40?1:0;
  }

  var silenceLimit=Math.max(1e-5,maxRms*.01);
  var smoothed=new Uint8Array(frameCount);
  for(f=0;f<frameCount;f++){
    var votes=0,total=0;
    for(i=f-2;i<=f+2;i++){
      if(i<0||i>=frameCount)continue;
      total++;
      if(voiced[i]&&rms[i]>=silenceLimit)votes++;
    }
    smoothed[f]=(votes>=3&&rms[f]>=silenceLimit)?1:0;
  }

  var marks=[],runStart;
  f=0;
  while(f<frameCount){
    if(!smoothed[f]){f++;continue;}
    runStart=f;
    while(f<frameCount&&smoothed[f])f++;
    var runEnd=f-1;
    var runPeriods=[];
    for(i=runStart;i<=runEnd;i++)if(periods[i]>0)runPeriods.push(periods[i]);
    var dsMedian=median(runPeriods);
    if(dsMedian<=0){continue;}
    var med=dsMedian*(sampleRate/dsr);
    var runSampleStart=runStart*hop*(sampleRate/dsr);
    var runSampleEnd=(runEnd*hop+frameLen)*(sampleRate/dsr);
    runSampleStart=Math.max(0,Math.floor(runSampleStart));
    runSampleEnd=Math.min(clean.length,Math.ceil(runSampleEnd));

    var strongest=-1,strongestVal=-2;
    for(i=runStart;i<=runEnd;i++){
      if(vals[i]>strongestVal){strongestVal=vals[i];strongest=i;}
    }
    if(strongest<0)continue;
    var seedFrame=strongest*hop*(sampleRate/dsr);
    var seedFrom=Math.max(0,Math.floor(seedFrame));
    var seedTo=Math.min(clean.length,Math.ceil(seedFrame+frameLen*(sampleRate/dsr)));
    var seed=seedFrom,peak=0,current;
    for(i=seedFrom;i<seedTo;i++){
      current=Math.abs(clean[i]);
      if(current>peak){peak=current;seed=i;}
    }
    if(peak<=0)continue;
    var sign=clean[seed]>=0?1:-1;
    var positions=[seed],p=med,target,lo,hi,best,bestProduct;

    var alignedPeak=function(from,to,predicted){
      if(from<0)from=0;
      if(to>clean.length)to=clean.length;
      if(to<=from)return -1;
      var at=Math.floor((from+to)/2),bestValue=-Infinity,index=-1,v;
      for(var q=from;q<to;q++){
        v=clean[q]*sign;
        if(v>bestValue){bestValue=v;index=q;}
      }
      return index;
    };

    current=seed;
    while(true){
      p=Math.max(med*.6,Math.min(med*1.7,p));
      target=current+p;
      lo=Math.round(target-.35*p);hi=Math.round(target+.35*p);
      best=alignedPeak(lo,hi,target);
      if(best<0)break;
      if(best<=current||best-current<med*.6||best-current>med*1.7)break;
      positions.push(best);
      p=best-current;
      current=best;
      if(current>=runSampleEnd)break;
    }

    p=med;current=seed;
    while(true){
      p=Math.max(med*.6,Math.min(med*1.7,p));
      target=current-p;
      lo=Math.round(target-.35*p);hi=Math.round(target+.35*p);
      best=alignedPeak(lo,hi,target);
      if(best<0)break;
      if(best>=current||current-best<med*.6||current-best>med*1.7)break;
      positions.push(best);
      p=current-best;
      current=best;
      if(current<=runSampleStart)break;
    }

    positions.sort(function(a,b){return a-b;});
    for(i=0;i<positions.length;i++){
      var next=positions[i+1],prev=positions[i-1],period=med;
      if(i>0&&i<positions.length-1)period=(positions[i+1]-positions[i-1])/2;
      else if(i<positions.length-1)period=positions[i+1]-positions[i];
      else if(i>0)period=positions[i]-positions[i-1];
      period=Math.max(med*.6,Math.min(med*1.7,period));
      if(!marks.length||positions[i]>marks[marks.length-1].pos+1)marks.push({pos:positions[i],p:period});
    }
  }
  marks.sort(function(a,b){return a.pos-b.pos;});
  return marks;
};

var cubicSample=function(input,pos){
  var n=input.length;
  if(pos<1||pos>n-2)return 0;
  var i=Math.floor(pos),t=pos-i;
  var p0=input[i-1],p1=input[i],p2=input[i+1],p3=input[i+2];
  return .5*((2*p1)+(-p0+p2)*t+(2*p0-5*p1+4*p2-p3)*t*t+(-p0+3*p1-3*p2+p3)*t*t*t);
};

var shift=function(samples,options){
  if(!samples||!samples.length)return new Float32Array(0);
  var opts=options||{};
  var sampleRate=Math.max(8000,Math.min(96000,Math.round(opts.sampleRate||48000)));
  var pitch=opts.pitch;
  if(!isFinite(pitch)||pitch<=0)pitch=1;
  pitch=Math.max(.5,Math.min(2,pitch));
  var formant=opts.formant;
  if(!isFinite(formant)||formant<=0)formant=1;
  formant=Math.max(.70,Math.min(1.40,formant));
  var fadeEdges=opts.fadeEdges!==false;
  if(Math.abs(pitch-1)<.0001&&Math.abs(formant-1)<.0001){
    var copy=new Float32Array(samples.length),ci;
    for(ci=0;ci<samples.length;ci++)copy[ci]=samples[ci];
    return copy;
  }

  var n=samples.length,input=new Float32Array(n),i;
  for(i=0;i<n;i++)input[i]=samples[i];
  var marks=analyzeMarks(input,sampleRate);
  var out=new Float32Array(n),wsum=new Float32Array(n);
  var grid=Math.max(32,Math.round(sampleRate*.005));
  var o=0,mi=0,m,distance,center,period,grainLen,half,j,idx,w,value,sourcePos;

  var addVoiced=function(mark,outCenter){
    period=Math.max(8,mark.p);
    grainLen=Math.max(16,Math.round(2*period/formant));
    half=grainLen>>1;
    for(j=0;j<grainLen;j++){
      idx=outCenter-half+j;
      if(idx<0||idx>=n)continue;
      sourcePos=mark.pos+(j-half)*formant;
      value=cubicSample(input,sourcePos);
      w=.5*(1-Math.cos(6.283185307179586*j/grainLen));
      out[idx]+=value*w;wsum[idx]+=w;
    }
  };

  var addUnvoiced=function(outCenter){
    grainLen=grid*2;half=grid;
    for(j=0;j<grainLen;j++){
      idx=outCenter-half+j;
      if(idx<0||idx>=n)continue;
      sourcePos=outCenter-half+j;
      if(sourcePos>=0&&sourcePos<n)out[idx]+=input[sourcePos];
      wsum[idx]+=1;
    }
  };

  while(o<n){
    while(mi+1<marks.length&&Math.abs(marks[mi+1].pos-o)<Math.abs(marks[mi].pos-o))mi++;
    m=marks.length?marks[mi]:null;
    center=Math.round(o);
    if(m&&Math.abs(o-m.pos)<=m.p*1.6){
      addVoiced(m,center);
      o+=m.p/pitch;
    }else{
      addUnvoiced(center);
      o+=grid;
    }
  }

  for(i=0;i<n;i++){
    w=Math.max(wsum[i],.2);
    out[i]/=w;
    if(!isFinite(out[i])||isNaN(out[i]))out[i]=0;
  }
  var fade=Math.min(Math.round(sampleRate*.005),Math.floor(n/2)),fi;
  if(fadeEdges)for(fi=0;fi<fade;fi++){
    out[fi]*=fi/fade;
    out[n-1-fi]*=fi/fade;
  }
  var peak=0,av;
  for(i=0;i<n;i++){av=Math.abs(out[i]);if(av>peak)peak=av;}
  if(peak>.99){var scale=.99/peak;for(i=0;i<n;i++)out[i]*=scale;}
  return out;
};

return {shift:shift,version:'td-psola-es5-1'};
})();

if(typeof window!=='undefined')window.NaturalVoice=NaturalVoice;
if(typeof module!=='undefined'&&typeof module.exports!=='undefined')module.exports=NaturalVoice;
