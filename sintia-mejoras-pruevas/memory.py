"""Categorized local memory with lightweight semantic retrieval (stdlib only)."""
from __future__ import annotations
import math, re, sqlite3, threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

_WORDS = re.compile(r"[\wáéíóúüñ]{2,}", re.IGNORECASE)
_STOP = set("para pero porque como donde cuando esta este esto estas estos tiene tengo hacer puede puedo quiero una uno unos unas con sin sobre desde hasta que del las los por más menos muy también".split())
CATEGORIES = {
 "preferencias":{"prefiero","gusta","gustan","odio","quiero"},
 "proyectos":{"proyecto","sintia","kebianos","codigo","código","programa","desarrollar"},
 "personas":{"persona","amigo","amiga","profesor","instructor","familia"},
 "tareas":{"recordar","pendiente","tarea","mañana","fecha","entrega"},
 "estudios":{"estudiar","clase","curso","sena","tecnologia","tecnología","aprender"},
}
def terms(text):
 return [w.casefold() for w in _WORDS.findall(text or "") if w.casefold() not in _STOP]
def categorize(text):
 tokens=set(terms(text)); scores={c:len(tokens & words) for c,words in CATEGORIES.items()}
 best=max(scores,key=scores.get)
 return best if scores[best] else "general"
def _cosine(a,b):
 common=set(a)&set(b); dot=sum(a[k]*b[k] for k in common)
 na=math.sqrt(sum(v*v for v in a.values())); nb=math.sqrt(sum(v*v for v in b.values()))
 return dot/(na*nb) if na and nb else 0.0

class SmartMemory:
 """SQLite memory with categories and TF-IDF cosine ranking."""
 def __init__(self,path,enabled=True):
  self.path=Path(path); self.enabled=enabled; self._lock=threading.RLock()
  if enabled:
   self.path.parent.mkdir(parents=True,exist_ok=True)
   with self._db() as db:
    db.execute("CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY,created_at TEXT NOT NULL,category TEXT NOT NULL,user_text TEXT NOT NULL,assistant_text TEXT NOT NULL)")
    db.execute("CREATE INDEX IF NOT EXISTS memories_category ON memories(category)")
 def _db(self):
  db=sqlite3.connect(self.path,timeout=10); db.row_factory=sqlite3.Row; return db
 def add(self,user_text,assistant_text,category=None):
  if not self.enabled or not user_text.strip(): return None
  category=category or categorize(user_text)
  if category not in {*CATEGORIES,"general"}: category="general"
  with self._lock,self._db() as db:
   cur=db.execute("INSERT INTO memories(created_at,category,user_text,assistant_text) VALUES(?,?,?,?)",(datetime.now(timezone.utc).isoformat(),category,user_text.strip(),assistant_text.strip()))
   db.execute("DELETE FROM memories WHERE id NOT IN (SELECT id FROM memories ORDER BY id DESC LIMIT 2000)")
   return int(cur.lastrowid)
 def search(self,query,category=None,limit=5):
  if not self.enabled or not terms(query): return []
  with self._lock,self._db() as db:
   sql="SELECT * FROM memories WHERE category=? ORDER BY id DESC LIMIT 2000" if category else "SELECT * FROM memories ORDER BY id DESC LIMIT 2000"
   rows=db.execute(sql,(category,) if category else ()).fetchall()
  docs=[Counter(terms(r["user_text"]+" "+r["assistant_text"])) for r in rows]; q=Counter(terms(query))
  df=Counter(t for doc in docs for t in doc)
  qv=Counter({t:v*math.log((len(docs)+1)/(df[t]+1)+1) for t,v in q.items()})
  ranked=[]
  for row,doc in zip(rows,docs):
   dv=Counter({t:v*math.log((len(docs)+1)/(df[t]+1)+1) for t,v in doc.items()})
   score=_cosine(qv,dv)
   if score>=0.08: ranked.append((score,dict(row)))
  ranked.sort(key=lambda x:(x[0],x[1]["id"]),reverse=True)
  return [{"score":round(s,4),**r} for s,r in ranked[:max(1,min(limit,10))]]
 def forget(self,category=None):
  if not self.enabled:return 0
  with self._lock,self._db() as db:
   cur=db.execute("DELETE FROM memories WHERE category=?" if category else "DELETE FROM memories",(category,) if category else ())
   return cur.rowcount
 def categories(self):
  if not self.enabled:return {}
  with self._lock,self._db() as db:
   return {r["category"]:r["n"] for r in db.execute("SELECT category,COUNT(*) n FROM memories GROUP BY category")}
