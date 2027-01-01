import React from 'react';
import {AbsoluteFill, Easing, Img, OffthreadVideo, Sequence, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';
import type {MotionKeyframe, MotionLayer, MotionPose} from '../motionTypes';
import type {SceneTemplateProps} from '../types';
import {CJK_FONT_STACK} from '../types';
import {TransitionLayer} from '../components/TransitionLayer';

const BASE:MotionPose={x:0,y:0,scale_x:1,scale_y:1,rotate:0,rotate_x:0,rotate_y:0,depth:0,opacity:1,reveal:1,blur:0,brightness:1,value:0};
const clamp=(n:number,min=0,max=1)=>Math.max(min,Math.min(max,n));
export function evaluatePose(keys:MotionKeyframe[], t:number):MotionPose {
 if(!keys.length)return {...BASE};
 const first=keys[0],last=keys[keys.length-1];
 if(t<=first.at)return {...BASE,...first.pose};
 if(t>=last.at)return {...BASE,...last.pose};
 const i=keys.findIndex(k=>k.at>t),a=keys[i-1],b=keys[i];
 const raw=clamp((t-a.at)/(b.at-a.at));
 const ease=a.easing==='hold'?0:a.easing==='linear'?raw:a.easing==='ease_in'?Easing.in(Easing.cubic)(raw):a.easing==='ease_out'?Easing.out(Easing.cubic)(raw):a.easing==='spring'?1-Math.exp(-7*raw)*Math.cos(12*raw):Easing.inOut(Easing.cubic)(raw);
 const p={...BASE,...a.pose},q={...BASE,...b.pose};
 return Object.fromEntries(Object.keys(BASE).map(k=>{const key=k as keyof MotionPose;return [key,p[key]+(q[key]-p[key])*ease]})) as unknown as MotionPose;
}
function transform(p:MotionPose,w:number,h:number):string {return `translate3d(${p.x*w}px,${p.y*h}px,${p.depth*w}px) rotateX(${p.rotate_x}deg) rotateY(${p.rotate_y}deg) rotate(${p.rotate}deg) scale(${Math.max(.01,p.scale_x)},${Math.max(.01,p.scale_y)})`}
function clip(l:MotionLayer,p:MotionPose):string|undefined {
 const a=clamp(p.reveal)*100;
 if(l.mask==='wipe_left')return `inset(0 ${100-a}% 0 0)`;
 if(l.mask==='wipe_right')return `inset(0 0 0 ${100-a}%)`;
 if(l.mask==='wipe_up')return `inset(${100-a}% 0 0 0)`;
 if(l.mask==='circle')return `circle(${a*.72}% at 50% 50%)`;
 return undefined;
}
function Chart({layer,pose}:{layer:MotionLayer,pose:MotionPose}) {
 const values=layer.data,lo=Math.min(0,...values.map(v=>v.value)),hi=Math.max(0,...values.map(v=>v.value)),span=Math.max(1e-9,hi-lo),zero=(0-lo)/span*100;
 return <div style={{height:'100%',width:'100%',display:'flex',flexDirection:'column',justifyContent:'space-evenly',gap:6,color:layer.fill,fontFamily:CJK_FONT_STACK}}>{values.map((v,i)=>{const point=(v.value-lo)/span*100;return <div key={i} style={{display:'grid',gridTemplateColumns:'25% 1fr 16%',alignItems:'center',fontSize:'inherit'}}><span>{v.label}</span><div style={{height:22,position:'relative',background:'#FFFFFF18'}}><div style={{position:'absolute',left:`${zero}%`,height:'100%',width:1,background:'#FFFFFF66'}}/><div style={{position:'absolute',left:`${v.value<0?zero-(zero-point)*clamp(pose.reveal):zero}%`,width:`${Math.abs(point-zero)*clamp(pose.reveal)}%`,height:'100%',background:v.color}}/></div><span style={{textAlign:'right'}}>{v.value}</span></div>})}</div>
}
function Body({l,p,h,mediaUrl=staticFile}:{l:MotionLayer,p:MotionPose,h:number,mediaUrl?:(path:string)=>string}){
 const text=l.kind==='counter'?`${l.text}${Math.round(p.value).toLocaleString('en-US')}`:l.mask==='typewriter'?Array.from(l.text).slice(0,Math.ceil(Array.from(l.text).length*clamp(p.reveal))).join(''):l.text;
 const {fps}=useVideoConfig();
 if(l.kind==='image')return <Img src={mediaUrl(l.asset!)} style={{width:'100%',height:'100%',objectFit:l.fit}}/>;
 if(l.kind==='video')return <OffthreadVideo src={mediaUrl(l.asset!)} muted startFrom={Math.round(l.media_in_seconds*fps)} playbackRate={l.playback_rate} style={{width:'100%',height:'100%',objectFit:l.fit}}/>;
 if(l.kind==='path')return <svg viewBox="0 0 100 100" preserveAspectRatio="none" style={{width:'100%',height:'100%',overflow:'visible'}}><path d={`${l.points.map((q,i)=>`${i?'L':'M'} ${q.x*100} ${q.y*100}`).join(' ')} ${l.closed?'Z':''}`} fill={l.closed?l.fill:'none'} stroke={l.stroke} strokeWidth={l.stroke_width*100} pathLength={1} strokeDasharray={1} strokeDashoffset={1-clamp(p.reveal)}/></svg>;
 if(l.kind==='chart')return <Chart layer={l} pose={p}/>;
 if(l.kind==='rect'||l.kind==='ellipse')return <div style={{width:'100%',height:'100%',background:l.fill,border:l.stroke_width?`${l.stroke_width*h}px solid ${l.stroke}`:undefined,borderRadius:l.kind==='ellipse'?'50%':`${100*l.radius}%`,boxSizing:'border-box'}}/>;
 if(l.kind==='text_mask')return <div style={{width:'100%',height:'100%',display:'grid',placeItems:'center',backgroundImage:`url(${mediaUrl(l.asset!)})`,backgroundSize:l.fit==='fill'?'100% 100%':l.fit,backgroundPosition:'center',WebkitBackgroundClip:'text',color:'transparent',fontWeight:l.font_weight,fontSize:l.font_size*h,whiteSpace:'pre-wrap'}}>{text}</div>;
 if(l.kind==='text'||l.kind==='counter')return <div style={{width:'100%',height:'100%',display:'flex',alignItems:'center',justifyContent:l.align==='left'?'flex-start':l.align==='right'?'flex-end':'center',whiteSpace:'pre-wrap',textAlign:l.align,color:l.fill,fontWeight:l.font_weight,overflowWrap:'anywhere',lineHeight:1.12}}>{text}</div>;
 return null;
}
export const MotionScene:React.FC<SceneTemplateProps>=({scene,mediaUrl})=>{
 const f=useCurrentFrame(),{width,height}=useVideoConfig(),m=scene.visual_props.motion;
 if(!m)throw new Error('MotionScene needs a validated graph');
 const total=Math.max(1,scene.duration_frames),t=clamp(f/Math.max(1,total-1)),cam=evaluatePose(m.camera,t);
 const draw=(parent:string|null,w:number,h:number):React.ReactNode=>m.layers.filter(l=>(l.parent??null)===parent).sort((a,b)=>a.z-b.z).map(l=>{
   const start=Math.min(total-1,Math.round(l.start*total)),end=Math.max(start+1,Math.min(total,Math.round(l.end*total)));
   if(f<start||f>=end)return null;
   const pose=evaluatePose(l.keyframes,clamp((f-start)/Math.max(1,end-start-1)));
   const lw=l.width*w,lh=l.height*h;
   return <div key={l.id} style={{position:'absolute',left:l.x*w,top:l.y*h,width:lw,height:lh,transform:transform(pose,w,h),transformStyle:'preserve-3d',transformOrigin:'center',opacity:clamp(pose.opacity),clipPath:clip(l,pose),filter:`blur(${Math.max(0,pose.blur)}px) brightness(${Math.max(0,pose.brightness)})`,mixBlendMode:l.blend,fontFamily:CJK_FONT_STACK,fontSize:l.font_size*height,overflow:'visible'}}>{l.kind==='group'?draw(l.id,lw,lh):l.kind==='video'?<Sequence from={start} durationInFrames={end-start} layout="none"><Body l={l} p={pose} h={height} mediaUrl={mediaUrl}/></Sequence>:<Body l={l} p={pose} h={height} mediaUrl={mediaUrl}/>}</div>;
 });
 return <AbsoluteFill style={{background:m.background,overflow:'hidden',perspective:width*1.3}}><AbsoluteFill style={{transform:transform(cam,width,height),transformStyle:'preserve-3d',opacity:clamp(cam.opacity),filter:`blur(${Math.max(0,cam.blur)}px) brightness(${Math.max(0,cam.brightness)})`}}>{draw(null,width,height)}</AbsoluteFill></AbsoluteFill>;
};

/** The same isolated shot wrapper is used by the editor Player and production timeline. */
export const MotionShot:React.FC<SceneTemplateProps>=props=> <AbsoluteFill style={{background:props.scene.visual_props.motion?.background}}><TransitionLayer durationFrames={props.scene.duration_frames} transition={props.scene.transition}><MotionScene {...props}/></TransitionLayer></AbsoluteFill>;
