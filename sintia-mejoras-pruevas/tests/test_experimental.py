import tempfile,unittest,sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from memory import SmartMemory,categorize
from personality import detect_context,personality_context
from voice import AdaptiveVAD
from conversation import ConversationMode
from tools import DesktopTools,ToolError,ConfirmedAutomation
class FakeClock:
 def __init__(self): self.now=100.0
 def __call__(self): return self.now
class ExperimentalTests(unittest.TestCase):
 def test_memory_categories_and_semantic_retrieval(self):
  with tempfile.TemporaryDirectory() as tmp:
   mem=SmartMemory(Path(tmp)/"m.sqlite3"); mem.add("Estoy desarrollando mi proyecto Sintia en Python","Perfecto")
   mem.add("Prefiero juegos de exploración","Lo tendré presente")
   self.assertEqual(categorize("Me gusta esta opción"),"preferencias")
   self.assertTrue(mem.search("programación del asistente Sintia"))
   self.assertEqual(mem.categories()["proyectos"],1); self.assertEqual(mem.forget("proyectos"),1)
 def test_memory_disabled(self):
  with tempfile.TemporaryDirectory() as tmp:
   mem=SmartMemory(Path(tmp)/"m.sqlite3",enabled=False)
   self.assertIsNone(mem.add("hola","hola")); self.assertEqual(mem.search("hola"),[])
 def test_personality_context(self):
  self.assertEqual(detect_context("Tengo un error en Python"),"development")
  self.assertIn("tutora",personality_context("explícame este concepto"))
 def test_vad_hysteresis(self):
  vad=AdaptiveVAD(threshold=0.02,hangover_frames=2)
  self.assertFalse(vad.process(0.001)); self.assertTrue(vad.process(0.08))
  self.assertTrue(vad.process(0.001)); self.assertFalse(vad.process(0.001))
 def test_followup_window(self):
  clock=FakeClock(); mode=ConversationMode(5,clock); mode.begin()
  self.assertTrue(mode.accepts_without_wake_word()); clock.now+=6
  self.assertFalse(mode.accepts_without_wake_word())
 def test_workspace_guard(self):
  with tempfile.TemporaryDirectory() as tmp:
   tools=DesktopTools(tmp); Path(tmp,"hello.txt").write_text("hola",encoding="utf-8")
   self.assertEqual(tools.read_file("hello.txt"),"hola")
   with self.assertRaises(ToolError): tools.read_file("../outside.txt")
 def test_automation_requires_confirmation(self):
  automation=ConfirmedAutomation(); called=[]
  token=automation.propose("test",lambda:called.append(True)); self.assertEqual(called,[])
  automation.confirm(token); self.assertEqual(called,[True])
  with self.assertRaises(ToolError): automation.confirm(token)
if __name__=="__main__": unittest.main()
