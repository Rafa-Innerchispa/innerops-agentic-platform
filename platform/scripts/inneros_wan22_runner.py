#!/usr/bin/env python3
"""CreatorCore Wan 2.2 TI2V-5B text-to-video runner under GPU lease router."""
from __future__ import annotations
import argparse, json, os, sys, time
from pathlib import Path
import httpx

ROUTER=os.getenv("INNEROS_GPU_ROUTER_URL","http://127.0.0.1:8799").rstrip("/")
COMFY=os.getenv("INNEROS_AMD_COMFYUI_URL","http://192.168.1.5:8188").rstrip("/")
MODEL="wan2.2_ti2v_5B_fp16.safetensors"; TEXT_ENCODER="umt5_xxl_fp16.safetensors"; VAE="wan2.2_vae.safetensors"

def workflow(prompt: str, negative: str, prefix: str, *, width: int, height: int, length: int, fps: float, steps: int, cfg: float, shift: float, seed: int, start_image_name: str | None = None) -> dict:
    wf = {
      "1":{"class_type":"UNETLoader","inputs":{"unet_name":MODEL,"weight_dtype":"default"}},
      "2":{"class_type":"CLIPLoader","inputs":{"clip_name":TEXT_ENCODER,"type":"wan"}},
      "3":{"class_type":"VAELoader","inputs":{"vae_name":VAE}},
      "4":{"class_type":"CLIPTextEncode","inputs":{"text":prompt,"clip":["2",0]}},
      "5":{"class_type":"CLIPTextEncode","inputs":{"text":negative,"clip":["2",0]}},
      "6":{"class_type":"ModelSamplingSD3","inputs":{"model":["1",0],"shift":float(shift)}},
      "7":{"class_type":"Wan22ImageToVideoLatent","inputs":{"vae":["3",0],"width":int(width),"height":int(height),"length":int(length),"batch_size":1}},
      "8":{"class_type":"KSampler","inputs":{"model":["6",0],"positive":["4",0],"negative":["5",0],"latent_image":["7",0],"seed":int(seed),"steps":int(steps),"cfg":float(cfg),"sampler_name":"euler","scheduler":"simple","denoise":1.0}},
      # Wan 2.2 VAE decode full-frame needs ~12.4 GB and OOMs on the 32 GB
      # R9700 after sampling; ComfyUI then falls back to very slow 256px
      # tiles. Decode directly with 512px spatial tiles to keep VRAM bounded.
      # IMPORTANT: Wan's causal video VAE must see the WHOLE temporal axis in
      # one call. temporal_size is divided by the VAE temporal compression
      # (4) inside VAEDecodeTiled; 64 -> 16 latent frames split the clip in
      # two and produced dark/black frames. 1024 -> 256 latent frames keeps
      # all 31 latents of a 121-frame clip in a single temporal tile, so only
      # space is tiled (same code path as ComfyUI's own tiled fallback, but
      # with 512px tiles instead of 256px).
      "9":{"class_type":"VAEDecodeTiled","inputs":{
        "samples":["8",0],"vae":["3",0],
        "tile_size":int(os.getenv("INNEROS_WAN_VAE_TILE_SIZE","512")),
        "overlap":int(os.getenv("INNEROS_WAN_VAE_OVERLAP","64")),
        "temporal_size":int(os.getenv("INNEROS_WAN_VAE_TEMPORAL_SIZE","1024")),
        "temporal_overlap":int(os.getenv("INNEROS_WAN_VAE_TEMPORAL_OVERLAP","8")),
      }},
      "10":{"class_type":"CreateVideo","inputs":{"images":["9",0],"fps":float(fps)}},
      "11":{"class_type":"SaveVideo","inputs":{"video":["10",0],"filename_prefix":prefix,"format":"mp4","codec":"h264"}},
    }
    if start_image_name:
        wf["12"] = {"class_type": "LoadImage", "inputs": {"image": start_image_name}}
        wf["7"]["inputs"]["start_image"] = ["12", 0]
    return wf

def run(*, prompt: str, negative: str, output_mp4: Path, job_id: str, ttl_sec: int=1800, width:int=768,height:int=448,length:int=49,fps:float=24.0,steps:int=12,cfg:float=5.0,shift:float=8.0,seed:int=101,timeout_s:int=1500) -> dict:
    output_mp4.parent.mkdir(parents=True,exist_ok=True); prefix=output_mp4.stem
    with httpx.Client(timeout=30,trust_env=False) as c:
        acq=c.post(ROUTER+"/lease/acquire",json={"job_id":job_id,"ttl_sec":ttl_sec})
        if acq.status_code!=200: return {"ok":False,"error":"lease_acquire_failed","status":acq.status_code,"detail":acq.text[:500]}
        token=acq.json()["lease_token"]
    t0=time.time(); result:dict
    try:
        wf=workflow(prompt,negative,prefix,width=width,height=height,length=length,fps=fps,steps=steps,cfg=cfg,shift=shift,seed=seed)
        with httpx.Client(timeout=httpx.Timeout(30.0,read=180.0),trust_env=False) as c:
            r=c.post(COMFY+"/prompt",json={"prompt":wf});
            if r.status_code!=200: return {"ok":False,"error":"comfy_prompt_error","status":r.status_code,"detail":r.text[:600]}
            pid=r.json()["prompt_id"]; deadline=time.monotonic()+timeout_s; hist=None
            while time.monotonic()<deadline:
                try: hist=c.get(f"{COMFY}/history/{pid}").json()
                except httpx.TimeoutException: continue
                if pid in hist: break
                time.sleep(2)
            if not hist or pid not in hist: return {"ok":False,"error":"timeout","prompt_id":pid,"elapsed_sec":round(time.time()-t0,1)}
            entry=hist[pid]; st=(entry.get("status") or {}).get("status_str")
            if st!="success": return {"ok":False,"error":f"comfy_exec_{st}","prompt_id":pid,"detail":json.dumps(entry.get("status"),ensure_ascii=False)[:700]}
            outs=(entry.get("outputs") or {}).get("11") or {}; files=outs.get("images",[])+outs.get("videos",[])
            if not files: return {"ok":False,"error":"no_video_output","prompt_id":pid,"outputs":list((entry.get("outputs") or {}).keys())}
            item=files[0]; dl=c.get(COMFY+"/view",params={"filename":item["filename"],"subfolder":item.get("subfolder",""),"type":item.get("type","output")},timeout=120)
            dl.raise_for_status(); output_mp4.write_bytes(dl.content)
            result={"ok":True,"engine":"wan2.2_ti2v_5B_fp16","model":MODEL,"text_encoder":TEXT_ENCODER,"vae":VAE,"prompt_id":pid,"mp4":str(output_mp4),"size_bytes":len(dl.content),"width":width,"height":height,"length":length,"fps":fps,"steps":steps,"cfg":cfg,"shift":shift,"seed":seed,"elapsed_sec":round(time.time()-t0,2)}
    finally:
        with httpx.Client(timeout=600,trust_env=False) as c:
            try: c.post(ROUTER+"/lease/release",json={"lease_token":token,"reason":"wan_job_finished"})
            except Exception as exc: print(json.dumps({"warning":"lease_release_failed","error":type(exc).__name__}),file=sys.stderr)
    return result

def main()->int:
    ap=argparse.ArgumentParser(); ap.add_argument("--prompt",required=True); ap.add_argument("--negative",default="blurry, low quality, distorted buildings, morphing, flicker, watermark, text, oversaturated"); ap.add_argument("--output",required=True,type=Path); ap.add_argument("--job-id",default="wan22_job"); ap.add_argument("--ttl-sec",type=int,default=1800); ap.add_argument("--width",type=int,default=768); ap.add_argument("--height",type=int,default=448); ap.add_argument("--length",type=int,default=49); ap.add_argument("--fps",type=float,default=24.0); ap.add_argument("--steps",type=int,default=12); ap.add_argument("--cfg",type=float,default=5.0); ap.add_argument("--shift",type=float,default=8.0); ap.add_argument("--seed",type=int,default=101); ap.add_argument("--timeout",type=int,default=1500)
    a=ap.parse_args(); res=run(prompt=a.prompt,negative=a.negative,output_mp4=a.output,job_id=a.job_id,ttl_sec=a.ttl_sec,width=a.width,height=a.height,length=a.length,fps=a.fps,steps=a.steps,cfg=a.cfg,shift=a.shift,seed=a.seed,timeout_s=a.timeout); print(json.dumps(res,ensure_ascii=False,indent=2)); return 0 if res.get("ok") else 1
if __name__=="__main__": raise SystemExit(main())
