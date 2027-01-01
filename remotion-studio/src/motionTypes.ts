export interface MotionPose { x:number; y:number; scale_x:number; scale_y:number; rotate:number; rotate_x:number; rotate_y:number; depth:number; opacity:number; reveal:number; blur:number; brightness:number; value:number }
export interface MotionKeyframe { at:number; pose:Partial<MotionPose>; easing?:'linear'|'ease_in'|'ease_out'|'ease_in_out'|'spring'|'hold' }
export interface MotionLayer {
 id:string; parent?:string|null; label?:string; kind:'group'|'text'|'counter'|'rect'|'ellipse'|'path'|'image'|'video'|'chart'|'text_mask'; start:number; end:number; z:number;
 x:number;y:number;width:number;height:number;fill:string;stroke:string;stroke_width:number;radius:number;text:string;font_size:number;font_weight:number;align:'left'|'center'|'right';
 mask:'none'|'wipe_left'|'wipe_right'|'wipe_up'|'circle'|'typewriter';blend:'normal'|'screen'|'multiply'|'overlay'|'lighten';points:{x:number;y:number}[]; closed:boolean;data:{label:string;value:number;color:string}[];asset?:string|null; fit:'contain'|'cover'|'fill';media_in_seconds:number;playback_rate:number;keyframes:MotionKeyframe[];
}
export interface MotionSceneSpec {duration_seconds:number;background:string;camera:MotionKeyframe[];layers:MotionLayer[];sounds:{id:string;at:number;sound:string;volume:number;duration_seconds:number;snap_to_beat:boolean}[];align_to_beat:boolean;recipe_reference?:string;}
