"""TAAMS AI Studio — local-only API bridge, Python standard library."""
import http.client
import base64, tempfile, wave, io
import argparse, json, os, secrets, subprocess, threading, time, urllib.request, urllib.error, webbrowser, re, shutil, socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'Data'
TOKEN = secrets.token_urlsafe(32)
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
LOCK = threading.Lock()
GEN = threading.Lock()
VOICE = threading.Lock()
JOBS = {}
JOBS_LOCK = threading.Lock()
PORTS = (11435, 11434, 11436)
OLLAMA = None
OWN = None
LOG = None
ACTIVE_MODEL_DIR = None
SETTINGS_FILE = DATA / "settings-v3.json"
PROFILES = {"assistant": ("Assistant", "Tu es un assistant utile et concis."), "jarvis": ("JARVIS", "Tu es JARVIS, un assistant personnel précis, efficace et courtois. Tu ne prétends pas pouvoir agir sur le PC."), "code": ("Développeur", "Tu es un assistant de programmation. Donne du code clair, explique les étapes et les limites."), "creative": ("Créatif", "Tu es un partenaire créatif. Propose des idées originales et concrètes."), "custom": ("Personnalisé", "")}

def settings():
    with LOCK:
        if SETTINGS_FILE.exists():
            return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    return {"profile":"assistant", "custom_prompt":"", "model_dir":"Models", "theme":"cyan", "stt":"auto", "tts":"auto"}

def catalog_favorites(value=None):
    path=DATA/'catalog-favorites.json'
    with LOCK:
        if value is None:
            if not path.exists(): return []
            value=json.loads(path.read_text(encoding='utf-8'))
            return value if isinstance(value,list) else []
        if not isinstance(value,list) or len(value)>500 or any(not isinstance(x,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)?(?::[A-Za-z0-9][A-Za-z0-9_.-]*)?',x) or len(x)>200 for x in value):
            raise ValueError('Favoris invalides.')
        DATA.mkdir(exist_ok=True)
        tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(list(dict.fromkeys(value)),ensure_ascii=False),encoding='utf-8'); tmp.replace(path)
        return list(dict.fromkeys(value))

def model_directory(value):
    if not isinstance(value,str) or len(value)>1024: raise ValueError("Chemin invalide.")
    value=value.strip() or "Models"
    if value.startswith(("\\", "//")): raise ValueError("Choisissez un disque local, pas un partage réseau.")
    path=Path(value)
    if not path.is_absolute():
        if value != "Models": raise ValueError("Chemin absolu requis, ou Models pour le dossier portable.")
        path=ROOT/"Models"
    path=path.resolve()
    if os.name=="nt":
        import ctypes
        if ctypes.windll.kernel32.GetDriveTypeW(str(path.anchor)) not in (2,3): raise ValueError("Disque local ou amovible requis.")
    if not path.is_dir() and value!="Models": raise ValueError("Le dossier doit déjà exister. Aucun fichier ne sera déplacé.")
    return path

def save_settings(d):
    cfg=settings()
    for key,allowed in (("profile",PROFILES),("theme",("cyan","violet","amber")),("stt",("auto","whisper","windows")),("tts",("auto","piper","windows"))):
        if key in d:
            if d[key] not in allowed: raise ValueError("Réglage invalide : "+key)
            cfg[key]=d[key]
    if "custom_prompt" in d:
        if not isinstance(d["custom_prompt"],str) or len(d["custom_prompt"])>6000: raise ValueError("Instructions personnalisées trop longues.")
        cfg["custom_prompt"]=d["custom_prompt"]
    if "model_dir" in d:
        model_directory(d["model_dir"]); cfg["model_dir"]=d["model_dir"].strip() or "Models"
    with LOCK:
        DATA.mkdir(exist_ok=True)
        tmp=SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(cfg,ensure_ascii=False,indent=2),encoding="utf-8"); tmp.replace(SETTINGS_FILE)
    return cfg

def engine_exe(name,filename):
    folder=ROOT/"Engines"/name
    direct=folder/filename
    if direct.is_file(): return direct
    return next((p for p in sorted(folder.rglob(filename)) if p.is_file()),None) if folder.is_dir() else None

def voice_status():
    whisper=engine_exe("Whisper","whisper-cli.exe")
    piper=engine_exe("Piper","piper.exe")
    wm=ROOT/"Engines"/"Whisper"/"Models"/"ggml-base.bin"
    pm=ROOT/"Engines"/"Piper"/"Voices"/"fr_FR-siwis-medium.onnx"
    return {"whisper":bool(whisper and wm.is_file()),"piper":bool(piper and pm.is_file() and Path(str(pm)+".json").is_file()),"windows":os.name=="nt"}

def run_voice(exe,args,stdin=None):
    try:
        result=subprocess.run([str(exe),*map(str,args)],input=stdin,stdout=subprocess.PIPE,stderr=subprocess.PIPE,cwd=exe.parent,timeout=180,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except subprocess.TimeoutExpired as e: raise RuntimeError("Délai du moteur vocal dépassé.") from e
    if result.returncode: raise RuntimeError("Moteur vocal : "+result.stderr[-1200:].decode("utf-8","replace"))

def transcribe(d):
    if not voice_status()["whisper"]: raise RuntimeError("Whisper absent. Lancez Preparer-Voix.bat.")
    raw=base64.b64decode(d.get("wav",""),validate=True)
    if not 44<len(raw)<=1000000: raise ValueError("Audio trop long ou vide (30 s max).")
    try:
        with wave.open(io.BytesIO(raw),"rb") as w:
            if (w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getcomptype())!=(1,2,16000,"NONE") or not 0<w.getnframes()<=480000: raise ValueError("Audio WAV PCM mono 16 kHz requis.")
            if len(w.readframes(w.getnframes()))!=w.getnframes()*2: raise ValueError("Audio tronqué.")
    except (wave.Error,EOFError) as e: raise ValueError("Fichier audio invalide.") from e
    with VOICE, tempfile.TemporaryDirectory(prefix="voice-",dir=DATA) as td:
        f=Path(td)/"input.wav"; f.write_bytes(raw); out=Path(td)/"result"
        run_voice(engine_exe("Whisper","whisper-cli.exe"),["-m",ROOT/"Engines"/"Whisper"/"Models"/"ggml-base.bin","-f",f,"-l","fr","-t",str(min(8,os.cpu_count() or 4)),"-ng","-nt","-otxt","-of",out])
        return {"text":out.with_suffix(".txt").read_text(encoding="utf-8-sig").strip()}

def synthesize(d):
    if not voice_status()["piper"]: raise RuntimeError("Piper absent. Lancez Preparer-Voix.bat.")
    text=d.get("text","")
    if not isinstance(text,str) or not text.strip(): raise ValueError("Texte vocal vide.")
    text=re.sub(r"```[\s\S]*?```"," Bloc de code. ",text[:4000]); text=re.sub(r"[*_`#]","",text)
    with VOICE, tempfile.TemporaryDirectory(prefix="voice-",dir=DATA) as td:
        f=Path(td)/"out.wav"; model=ROOT/"Engines"/"Piper"/"Voices"/"fr_FR-siwis-medium.onnx"
        run_voice(engine_exe("Piper","piper.exe"),["--model",model,"--output_file",f],(text.replace("\n"," ")+"\n").encode("utf-8"))
        if not f.is_file() or f.stat().st_size>25000000: raise RuntimeError("Audio Piper absent ou trop volumineux.")
        return {"wav":base64.b64encode(f.read_bytes()).decode("ascii")}


def ollama(path, data=None, timeout=300, port=None):
    p = port or OLLAMA
    if p not in PORTS: raise RuntimeError('Ollama non connecté.')
    body = None if data is None else json.dumps(data).encode('utf-8')
    req = urllib.request.Request(f'http://127.0.0.1:{p}{path}', body, {'Content-Type':'application/json'})
    try:
        with OPENER.open(req, timeout=timeout) as r: return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f'Ollama HTTP {e.code}: '+e.read(2000).decode('utf-8','replace')) from e
    except (OSError, ValueError) as e: raise RuntimeError(f'Ollama port {p}: {e}') from e

def find_engine(port=None):
    for p in ([port] if port else PORTS):
        try:
            if isinstance(ollama('/api/tags',timeout=2,port=p).get('models'),list): return p
        except RuntimeError: pass
    return None

def start_portable():
    global OWN, LOG, ACTIVE_MODEL_DIR
    exe = ROOT/'Engines'/'Ollama'/'ollama.exe'
    if not exe.is_file(): return None
    if find_engine(11436): raise RuntimeError('Port portable 11436 déjà utilisé. Fermez le serveur précédent.')
    ACTIVE_MODEL_DIR = model_directory(settings().get('model_dir','Models'))
    ACTIVE_MODEL_DIR.mkdir(exist_ok=True,parents=True)
    env = dict(os.environ, OLLAMA_HOST='127.0.0.1:11436', OLLAMA_MODELS=str(ACTIVE_MODEL_DIR), OLLAMA_NO_CLOUD='1', OLLAMA_CONTEXT_LENGTH='8192', OLLAMA_MAX_LOADED_MODELS='1')
    LOG = open(DATA/'ollama.log','ab')
    OWN = subprocess.Popen([str(exe),'serve'],cwd=exe.parent,env=env,stdout=LOG,stderr=subprocess.STDOUT)
    for _ in range(40):
        if OWN.poll() is not None: break
        if find_engine(11436): return 11436
        time.sleep(.5)
    raise RuntimeError('Moteur portable non démarré. Voir Data/ollama.log.')

def local_models():
    return [m for m in ollama('/api/tags',timeout=5).get('models',[]) if isinstance(m.get('name'),str) and ':cloud' not in m['name'].lower() and not m.get('remote_host') and not m.get('remote_model')]

def chat_events(d, stop):
    model=d.get('model'); prompt=d.get('prompt',''); previous=d.get('history',[])
    if not isinstance(prompt,str) or not prompt.strip() or len(prompt)>40000: raise ValueError('Message vide ou trop long.')
    if not isinstance(previous,list): raise ValueError('Historique invalide.')
    cfg=settings(); profile=d.get('profile',cfg.get('profile','assistant'))
    if profile not in PROFILES: raise ValueError('Profil inconnu.')
    instruction=cfg.get('custom_prompt','') if profile=='custom' else PROFILES[profile][1]
    messages=[{'role':'system','content':instruction+' Réponds en français, sauf demande contraire.'}]
    for m in previous[-20:]:
        if isinstance(m,dict) and m.get('role') in ('user','assistant') and isinstance(m.get('content'),str): messages.append({'role':m['role'],'content':m['content'][:40000]})
    messages.append({'role':'user','content':prompt})
    ctx=int(d.get('ctx',8192)); temp=float(d.get('temperature',.5))
    if ctx not in (2048,4096,8192,16384,32768) or not 0<=temp<=2: raise ValueError('Paramètres invalides.')
    keep=d.get('keep_alive','10m')
    if keep not in ('0','2m','10m','30m','1h'): raise ValueError('Maintien en mémoire invalide.')
    start=time.monotonic()
    if not GEN.acquire(blocking=False): raise RuntimeError('Une génération ou un téléchargement est déjà en cours.')
    try:
        if stop.is_set(): return
        if model not in [m['name'] for m in local_models()]: raise ValueError('Modèle local indisponible.')
        info=ollama('/api/show',{'model':model},timeout=10)
        if info.get('remote_host') or info.get('remote_model'): raise ValueError('Modèle distant refusé.')
        payload={'model':model,'messages':messages,'stream':True,'keep_alive':keep,'options':{'num_ctx':ctx,'temperature':temp,'num_predict':2048}}
        if 'thinking' in info.get('capabilities',[]): payload['think']=bool(d.get('think',False))
        yield {'type':'status','text':'Chargement du modèle…'}
        answer=''; first=None; final=None
        for item in ollama_events('/api/chat',payload,stop):
            if stop.is_set(): break
            msg=item.get('message',{}); text=msg.get('content','')
            if msg.get('thinking') and first is None: yield {'type':'status','text':'Raisonnement…'}
            if text:
                if first is None: first=time.monotonic()-start
                answer+=text; yield {'type':'delta','text':text}
            if item.get('done'): final=item; break
        if stop.is_set(): yield {'type':'cancelled'}; return
        if final is None: raise RuntimeError('Flux Ollama interrompu avant la fin.')
        if not answer: raise RuntimeError('Le modèle ne renvoie pas de texte. Essayez un autre modèle ou désactivez le raisonnement.')
        n=final.get('eval_count',0); ns=final.get('eval_duration',0)
        result={'model':model,'answer':answer,'seconds':round(time.monotonic()-start,2),'tokens':n,'tps':round(n*1e9/ns,1) if ns else None,'time':time.strftime('%Y-%m-%d %H:%M:%S'),'prompt':prompt,'mode':d.get('mode','chat'),'profile':profile,'first_token':round(first,2) if first is not None else None}
        for source,target in [('load_duration','load_seconds'),('prompt_eval_duration','prompt_seconds'),('eval_duration','generation_seconds'),('total_duration','ollama_seconds')]:
            value=final.get(source); result[target]=round(value/1e9,3) if isinstance(value,(int,float)) else None
        with LOCK:
            with (DATA/'history.jsonl').open('a',encoding='utf-8') as f: f.write(json.dumps(result,ensure_ascii=False)+'\n')
        yield {'type':'done','result':result}
    finally: GEN.release()

def ollama_events(path,payload,stop):
    if OLLAMA not in PORTS: raise RuntimeError('Ollama non connecté.')
    conn=http.client.HTTPConnection('127.0.0.1',OLLAMA,timeout=300)
    finished=threading.Event()
    conn.connect(); sock=conn.sock
    def watch():
        while not finished.wait(.15):
            if stop.is_set():
                try: sock.shutdown(socket.SHUT_RDWR)
                except OSError: pass
                return
    t=threading.Thread(target=watch,daemon=True); t.start()
    try:
        if stop.is_set(): return
        conn.request('POST',path,body=json.dumps(payload).encode('utf-8'),headers={'Content-Type':'application/json'})
        with conn.getresponse() as r:
            if r.status>=400: raise RuntimeError(f'Ollama HTTP {r.status}: '+r.read(2000).decode('utf-8','replace'))
            for line in r:
                if stop.is_set(): return
                if not line.strip(): continue
                item=json.loads(line)
                if item.get('error'): raise RuntimeError(str(item['error']))
                yield item
    except (OSError,ValueError,http.client.HTTPException) as e:
        if not stop.is_set(): raise RuntimeError(f'Flux Ollama : {e}') from e
    finally:
        finished.set(); conn.close()

def pull_events(d,stop):
    model=d.get('model','').strip()
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*(?:/[A-Za-z0-9][A-Za-z0-9_.-]*)?(?::[A-Za-z0-9][A-Za-z0-9_.-]*)?',model) or 'cloud' in model.lower(): raise ValueError('Nom de modèle local invalide.')
    if not GEN.acquire(blocking=False): raise RuntimeError('Une autre opération est en cours.')
    try:
        done=False
        for item in ollama_events('/api/pull',{'model':model,'stream':True},stop):
            yield {'type':'progress','status':item.get('status','Téléchargement'),'completed':item.get('completed',0),'total':item.get('total',0),'digest':item.get('digest','')}
            if item.get('status')=='success': done=True; break
        if stop.is_set(): yield {'type':'cancelled'}
        elif done: yield {'type':'done','result':{'model':model}}
        else: raise RuntimeError('Téléchargement interrompu.')
    finally: GEN.release()

def hardware():
    result={'gpus':[],'ram':None,'cpu':None,'disk':None,'loaded':[]}
    try:
        disk=shutil.disk_usage(ROOT); result['disk']={'total':disk.total,'free':disk.free}
        if os.name=='nt':
            import ctypes
            from ctypes import wintypes
            class Mem(ctypes.Structure):
                _fields_=[('length',wintypes.DWORD),('load',wintypes.DWORD)]+[(x,ctypes.c_ulonglong) for x in ('total','free','page_total','page_free','virtual_total','virtual_free','extended')]
            m=Mem(); m.length=ctypes.sizeof(m)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)): result['ram']={'total':m.total,'used':m.total-m.free}
            def ticks():
                a,b,c=(wintypes.FILETIME() for _ in range(3))
                if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(a),ctypes.byref(b),ctypes.byref(c)): return None
                return [(v.dwHighDateTime<<32)+v.dwLowDateTime for v in (a,b,c)]
            x=ticks(); time.sleep(.15); y=ticks()
            if x and y:
                i,k,u=[b-a for a,b in zip(x,y)]; result['cpu']=round(100*(1-i/(k+u))) if k+u else None
        elif Path('/proc/meminfo').exists():
            m={x.split(':')[0]:int(x.split()[1])*1024 for x in Path('/proc/meminfo').read_text().splitlines() if len(x.split())>1}
            result['ram']={'total':m['MemTotal'],'used':m['MemTotal']-m['MemAvailable']}
    except (OSError,ValueError,KeyError): pass
    try:
        r=subprocess.run(['nvidia-smi','--query-gpu=name,memory.used,memory.total,utilization.gpu,temperature.gpu','--format=csv,noheader,nounits'],capture_output=True,text=True,timeout=4,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if r.returncode==0:
            for line in r.stdout.splitlines():
                parts=[v.strip() for v in line.split(',')]
                if len(parts)==5: result['gpus'].append(dict(zip(('name','used','total','util','temp'),parts)))
    except (OSError,subprocess.TimeoutExpired): pass
    try: result['loaded']=ollama('/api/ps',timeout=2).get('models',[])
    except RuntimeError: pass
    return result

def speech(mode,text=''):
    if os.name!='nt': raise RuntimeError('La voix V1 nécessite Windows.')
    import base64
    # UTF-16LE encoded script; data is passed through stdin, not interpolated into code.
    if mode=='speak':
        script="""$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Speech; $s=New-Object System.Speech.Synthesis.SpeechSynthesizer; try { $v=$s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq 'fr' } | Select-Object -First 1; if(-not $v){throw 'Aucune voix francaise System.Speech installee.'}; $s.SelectVoice($v.VoiceInfo.Name); $text=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::ReadLine())); $s.Speak($text) } finally { $s.Dispose() }"""
    else:
        script="""$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Speech; $i=[System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | Where-Object {$_.Culture.TwoLetterISOLanguageName -eq 'fr'} | Select-Object -First 1; if(-not $i){throw 'Reconnaissance vocale francaise Windows non installee.'}; $s=New-Object System.Speech.Recognition.SpeechRecognitionEngine -ArgumentList $i; try {$s.SetInputToDefaultAudioDevice(); $s.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar)); $r=$s.Recognize([TimeSpan]::FromSeconds(10)); if($r){[Console]::WriteLine([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($r.Text)))} } finally {$s.Dispose()}"""
    exe=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32'/'WindowsPowerShell'/'v1.0'/'powershell.exe'
    with VOICE:
        r=subprocess.run([str(exe),'-NoProfile','-NonInteractive','-EncodedCommand',base64.b64encode(script.encode('utf-16le')).decode()],input=base64.b64encode(text[:4000].encode()).decode()+'\n',capture_output=True,text=True,errors='replace',timeout=90,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if r.returncode: raise RuntimeError('Voix Windows indisponible : '+r.stderr[-800:])
    return {'text':base64.b64decode(r.stdout.strip()).decode('utf-8') if mode=='listen' and r.stdout.strip() else ''}

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def reply(self,status,data,ctype='application/json; charset=utf-8'):
        b=json.dumps(data,ensure_ascii=False).encode() if not isinstance(data,bytes) else data
        self.send_response(status); self.send_header('Content-Type',ctype); self.send_header('Content-Length',str(len(b))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Referrer-Policy','no-referrer'); self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'"); self.end_headers(); self.wfile.write(b)
    def valid_host(self): return self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}'
    def authorized(self): return self.valid_host() and self.headers.get('X-TAAMS-Token')==TOKEN
    def do_GET(self):
        if not self.valid_host(): return self.reply(403,{'error':'Host interdit'})
        if self.path=='/': return self.reply(200,(ROOT/'web'/'index.html').read_text(encoding='utf-8').replace('__TOKEN__',TOKEN).encode(),'text/html; charset=utf-8')
        if self.path in ('/style.css','/app.js'):
            return self.reply(200,(ROOT/'web'/self.path[1:]).read_bytes(),'text/css' if self.path.endswith('css') else 'application/javascript')
        if not self.authorized(): return self.reply(403,{'error':'Accès refusé'})
        try:
            if self.path=='/api/models': return self.reply(200,{'port':OLLAMA,'models':local_models() if OLLAMA else [],'portable':OWN is not None})
            if self.path=='/api/catalog-favorites': return self.reply(200,{'favorites':catalog_favorites()})
            if self.path=='/api/settings': return self.reply(200,{'settings':settings(),'profiles':{k:v[0] for k,v in PROFILES.items()},'voice':voice_status(),'active_model_dir':str(ACTIVE_MODEL_DIR) if ACTIVE_MODEL_DIR else None})
            if self.path=='/api/system': return self.reply(200,hardware())
            if self.path=='/api/history':
                f=DATA/'history.jsonl'
                with LOCK: rows=[json.loads(line) for line in f.read_text(encoding='utf-8').splitlines()[-100:]] if f.exists() else []
                return self.reply(200,{'rows':rows})
            self.reply(404,{'error':'Introuvable'})
        except Exception as e: self.reply(400,{'error':str(e)})
    def do_POST(self):
        global OLLAMA
        if not self.authorized() or self.headers.get('Origin') not in (None,f'http://127.0.0.1:{self.server.server_port}'): return self.reply(403,{'error':'Accès refusé'})
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=2000000: raise ValueError('Taille de requête invalide.')
            d=json.loads(self.rfile.read(n)); path=self.path
            if path in ('/api/chat-stream','/api/pull-stream'): return self.stream_job(d,path)
            if path=='/api/stop':
                with JOBS_LOCK: stop=JOBS.get(d.get('job'))
                if stop: stop.set()
                result={'stopped':bool(stop)}
            elif path=='/api/chat':
                result=None
                for item in chat_events(d,threading.Event()):
                    if item['type']=='done': result=item['result']
                if result is None: raise RuntimeError('Réponse absente.')
            elif path=='/api/settings': result=save_settings(d)
            elif path=='/api/catalog-favorites': result={'favorites':catalog_favorites(d.get('favorites',[]))}
            elif path=='/api/transcribe': result=transcribe(d)
            elif path=='/api/synthesize': result=synthesize(d)
            elif path=='/api/speak': result=speech('speak',d.get('text',''))
            elif path=='/api/listen': result=speech('listen')
            elif path=='/api/reconnect':
                with GEN: OLLAMA=find_engine(11436 if OWN else None)
                result={'port':OLLAMA}
            else: return self.reply(404,{'error':'Introuvable'})
            self.reply(200,result)
        except Exception as e: self.reply(400,{'error':str(e)})

    def stream_job(self,d,path):
        job=d.get('job','')
        if not isinstance(job,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{8,80}',job): return self.reply(400,{'error':'Identifiant invalide.'})
        stop=threading.Event()
        with JOBS_LOCK:
            if job in JOBS: return self.reply(409,{'error':'Identifiant déjà utilisé.'})
            JOBS[job]=stop
        def send(item):
            self.wfile.write((json.dumps(item,ensure_ascii=False)+'\n').encode()); self.wfile.flush()
        events=None
        try:
            self.send_response(200); self.send_header('Content-Type','application/x-ndjson; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.end_headers()
            send({'type':'status','text':'Connexion à Ollama…'})
            events=chat_events(d,stop) if path=='/api/chat-stream' else pull_events(d,stop)
            for item in events: send(item)
        except (BrokenPipeError,ConnectionResetError): stop.set()
        except Exception as e:
            try: send({'type':'cancelled'} if stop.is_set() else {'type':'error','error':str(e)})
            except OSError: pass
        finally:
            stop.set()
            if events: events.close()
            with JOBS_LOCK: JOBS.pop(job,None)

def main():
    global OLLAMA
    p=argparse.ArgumentParser(); p.add_argument('--portable-engine',action='store_true'); p.add_argument('--no-browser',action='store_true'); p.add_argument('--port',type=int,default=0); a=p.parse_args()
    DATA.mkdir(exist_ok=True)
    try:
        OLLAMA=start_portable() if a.portable_engine else find_engine()
        if a.portable_engine and not OLLAMA: raise RuntimeError('Placez Ollama portable dans Engines/Ollama (voir README).')
        if not OLLAMA and not a.portable_engine: print('Ollama non détecté. Démarrez votre serveur puis cliquez Reconnecter.')
        server=ThreadingHTTPServer(('127.0.0.1',a.port),Handler); url=f'http://127.0.0.1:{server.server_port}/'; print('TAAMS AI Studio : '+url+' — Ctrl+C pour arrêter.',flush=True)
        if not a.no_browser: webbrowser.open(url)
        try: server.serve_forever()
        except KeyboardInterrupt: pass
        finally: server.server_close()
    finally:
        if OWN and OWN.poll() is None:
            OWN.terminate()
            try: OWN.wait(timeout=10)
            except subprocess.TimeoutExpired: OWN.kill(); OWN.wait()
        if LOG: LOG.close()
if __name__=='__main__': main()
