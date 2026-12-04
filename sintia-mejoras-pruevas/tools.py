"""Cross-platform allow-listed desktop tools. Never runs arbitrary shell commands."""
import os,platform,shutil,subprocess,webbrowser
from pathlib import Path
from urllib.parse import quote,urlparse
from urllib.request import Request,urlopen
class ToolError(RuntimeError): pass
class DesktopTools:
 def __init__(self,workspace,max_read_bytes=1_000_000):
  self.workspace=Path(workspace).expanduser().resolve(); self.workspace.mkdir(parents=True,exist_ok=True); self.max_read_bytes=max_read_bytes
 def _safe_path(self,relative):
  candidate=(self.workspace/relative).resolve()
  if candidate!=self.workspace and self.workspace not in candidate.parents: raise ToolError("Ruta fuera del espacio de trabajo.")
  return candidate
 def open_browser(self,url="https://www.google.com"):
  parsed=urlparse(url)
  if parsed.scheme not in {"http","https"} or not parsed.netloc: raise ToolError("Solo se permiten URLs HTTP/HTTPS.")
  return bool(webbrowser.open(url,new=2))
 def search_web(self,query):
  if not query.strip(): raise ToolError("La búsqueda está vacía.")
  return self.open_browser("https://www.google.com/search?q="+quote(query.strip()))
 def list_files(self,relative="."):
  path=self._safe_path(relative)
  if not path.is_dir(): raise ToolError("La ruta no es una carpeta.")
  return sorted(p.name for p in path.iterdir())
 def read_file(self,relative):
  path=self._safe_path(relative)
  if not path.is_file() or path.stat().st_size>self.max_read_bytes: raise ToolError("Archivo inexistente o demasiado grande.")
  return path.read_text(encoding="utf-8")
 def open_path(self,relative):
  path=self._safe_path(relative)
  if not path.exists(): raise ToolError("No existe esa ruta.")
  if os.name=="nt": os.startfile(str(path))
  elif platform.system()=="Darwin": subprocess.Popen(["open",str(path)])
  else:
   opener=shutil.which("xdg-open")
   if not opener: raise ToolError("No se encontró xdg-open.")
   subprocess.Popen([opener,str(path)])
  return True
 def fetch_text(self,url,max_bytes=500_000):
  parsed=urlparse(url)
  if parsed.scheme!="https" or not parsed.hostname: raise ToolError("La consulta directa requiere HTTPS.")
  req=Request(url,headers={"User-Agent":"Sintia-Experimental/0.1"})
  with urlopen(req,timeout=8) as response:
   if response.headers.get_content_type() not in {"text/plain","text/html","application/json"}: raise ToolError("Tipo de contenido no permitido.")
   data=response.read(max_bytes+1)
  if len(data)>max_bytes: raise ToolError("Respuesta demasiado grande.")
  return data.decode("utf-8",errors="replace")
 def development_status(self):
  return {"python":platform.python_version(),"os":platform.platform(),"workspace":str(self.workspace),"git":shutil.which("git") or "no disponible"}
class ConfirmedAutomation:
 def __init__(self): self._pending={}
 def propose(self,description,action):
  import secrets
  token=secrets.token_urlsafe(12); self._pending[token]=(description,action); return token
 def confirm(self,token):
  item=self._pending.pop(token,None)
  if item is None: raise ToolError("Confirmación inválida o ya utilizada.")
  description,action=item
  if not callable(action): raise ToolError("Acción no válida.")
  return action()
