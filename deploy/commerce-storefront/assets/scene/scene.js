/* Premium generated artwork animated by independent WebGL regions. */
import * as T from './three-runtime.js';
let started=false;
const boot=()=>{const target=document.querySelector('.hero-art,.hero-scene'),image=target?.querySelector('img');if(image&&!started){started=true;start(target,image);return true}return false};
if(!boot()){const observer=new MutationObserver(()=>{if(boot())observer.disconnect()});observer.observe(document.body,{childList:true,subtree:true});setTimeout(()=>observer.disconnect(),15000)}
async function start(target,image){
 const frame=document.createElement('div');frame.className='ic-live-frame';image.before(frame);frame.append(image);
 const artURL=new URL('scene-art.webp',import.meta.url);artURL.search=new URL(import.meta.url).search;image.src=artURL.href;
 const en=document.documentElement.lang.startsWith('en');
 image.alt=en?'A crystal spark connects knowledge, AI and applications. Concept illustration.':'Una chispa de cristal conecta conocimiento, IA y aplicaciones. Ilustración conceptual.';
 const canvas=document.createElement('canvas');canvas.setAttribute('aria-hidden','true');canvas.hidden=true;frame.append(canvas);
 let renderer,raf=0,disposed=false,visible=true,last=0,time=0,frames=0;
 const reduced=matchMedia('(prefers-reduced-motion:reduce)');
 try{
  renderer=new T.Renderer({canvas,alpha:false,antialias:false,powerPreference:'low-power'});
  renderer.setPixelRatio(Math.min(devicePixelRatio,1.5));renderer.outputColorSpace=T.SRGB;
  const scene=new T.Scene(),camera=new T.OrthographicCamera(-1,1,1,-1,.1,10);camera.position.z=1;
  const texture=await new T.TextureLoader().loadAsync(image.src);texture.colorSpace=T.SRGB;
  const uniforms={art:{value:texture},time:{value:0}};
  const material=new T.Shader({uniforms,toneMapped:false,depthTest:false,depthWrite:false,
   vertexShader:'varying vec2 vUv;void main(){vUv=uv;gl_Position=vec4(position.xy,0.,1.);}',
   fragmentShader:`uniform sampler2D art;uniform float time;varying vec2 vUv;
    vec2 size=vec2(1672.,941.);
    float region(vec2 p,vec2 a,vec2 b,float f){vec2 w=smoothstep(a,a+f,p)*(1.-smoothstep(b-f,b,p));return w.x*w.y;}
    vec2 turn(vec2 p,vec2 center,float angle){float c=cos(angle),s=sin(angle);p-=center;return vec2(c*p.x-s*p.y,s*p.x+c*p.y)+center;}
    vec2 curve(vec2 a,vec2 b,vec2 c,vec2 d,float t){float u=1.-t;return u*u*u*a+3.*u*u*t*b+3.*u*t*t*c+t*t*t*d;}
    void main(){vec2 p=vec2(vUv.x,1.-vUv.y)*size;vec2 q=p;
     float star=region(p,vec2(455.,40.),vec2(1170.,750.),85.);
     q+=star*(turn(p,vec2(834.,393.),sin(time*.33)*.012)-p);
     float orb=region(p,vec2(1140.,80.),vec2(1600.,418.),40.);
     q+=orb*(turn(p,vec2(1370.,249.),sin(time*.46)*.025)-p);
     for(int i=0;i<3;i++){float y=350.+float(i)*112.;float plate=region(p,vec2(80.,y),vec2(435.,y+110.),20.);q.y+=plate*sin(time*.85-float(i)*1.1)*4.;}
     float back=region(p,vec2(1300.,435.),vec2(1605.,650.),24.);
     float front=region(p,vec2(1160.,510.),vec2(1465.,715.),24.);
     q.y+=back*sin(time*.66+1.2)*3.;q.x+=front*sin(time*.57+2.1)*2.5;
     vec3 color=texture2D(art,vec2(q.x/size.x,1.-q.y/size.y)).rgb;
     float heart=exp(-dot((p-vec2(834.,393.))/110.,(p-vec2(834.,393.))/110.));
     color+=vec3(.04,.02,.009)*heart*(.5+.5*sin(time*1.15));
     float memory=region(p,vec2(90.,365.),vec2(425.,675.),22.);
     color+=vec3(.015,.008,.035)*memory*exp(-pow((p.x-(240.+125.*sin(time*.5)))/22.,2.));
     for(int i=0;i<2;i++){float t=fract(time*.12+float(i)*.5);vec2 a=curve(vec2(418.,516.),vec2(515.,530.),vec2(565.,465.),vec2(660.,446.),t);vec2 b=curve(vec2(995.,366.),vec2(1110.,345.),vec2(1120.,246.),vec2(1220.,261.),t);vec2 c=curve(vec2(1000.,473.),vec2(1100.,475.),vec2(1080.,576.),vec2(1190.,585.),t);float glow=exp(-dot(p-a,p-a)/22.)+exp(-dot(p-b,p-b)/22.)+exp(-dot(p-c,p-c)/22.);color+=vec3(.23,.13,.30)*glow;}
     gl_FragColor=vec4(color,1.);
     #include <colorspace_fragment>
    }`});
  const geometry=new T.Plane(2,2);scene.add(new T.Mesh(geometry,material));frame.dataset.scene='shader-illustration';
  const labels=document.createElement('div');labels.className='ic-scene-legend';labels.innerHTML=en?'<span>Knowledge</span><span>AI with purpose</span><span>Connected applications</span>':'<span>Conocimiento</span><span>IA con propósito</span><span>Aplicaciones conectadas</span>';frame.after(labels);
  const paused=()=>document.body.classList.contains('ic-motion-paused')||reduced.matches;
  const render=()=>{uniforms.time.value=time;renderer.render(scene,camera);frame.dataset.frame=String(++frames);frame.dataset.spark=(Math.sin(time*.33)*.012).toFixed(6);frame.dataset.memory=(Math.sin(time*.85)*4).toFixed(6);frame.dataset.ai=(Math.sin(time*.46)*.025).toFixed(6)};
  const stop=()=>{cancelAnimationFrame(raf);raf=0};
  function loop(now){raf=0;if(disposed||paused()||!visible||document.hidden)return;if(now-last<33){raf=requestAnimationFrame(loop);return}time+=Math.min((now-last)/1000,.08);last=now;render();raf=requestAnimationFrame(loop)}
  function sync(){stop();frame.dataset.state=paused()?'paused':!visible||document.hidden?'offscreen':'running';if(!paused()&&visible&&!document.hidden&&!disposed){last=performance.now();raf=requestAnimationFrame(loop)}}
  const resize=new ResizeObserver(()=>{if(frame.clientWidth&&frame.clientHeight){renderer.setSize(frame.clientWidth,frame.clientHeight,false);render()}});resize.observe(frame);
  const intersection=new IntersectionObserver(entries=>{visible=entries[0].isIntersecting;sync()},{rootMargin:'80px'});intersection.observe(frame);
  const mutation=new MutationObserver(sync);mutation.observe(document.body,{attributes:true,attributeFilter:['class']});
  reduced.addEventListener('change',sync);document.addEventListener('visibilitychange',sync);
  canvas.addEventListener('webglcontextlost',e=>{e.preventDefault();stop();frame.classList.remove('ic-live-ready');canvas.hidden=true;frame.dataset.state='fallback'});
  addEventListener('pagehide',e=>{stop();if(!e.persisted){disposed=true;resize.disconnect();intersection.disconnect();mutation.disconnect();texture.dispose();geometry.dispose();material.dispose();renderer.dispose()}});
  addEventListener('pageshow',e=>{if(e.persisted)sync()});
  renderer.setSize(frame.clientWidth,frame.clientHeight,false);render();canvas.hidden=false;frame.classList.add('ic-live-ready');sync();
 }catch{cancelAnimationFrame(raf);canvas.hidden=true;frame.classList.remove('ic-live-ready');frame.dataset.state='fallback';renderer?.dispose()}
}
