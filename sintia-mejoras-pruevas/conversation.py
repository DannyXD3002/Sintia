"""Follow-up state machine independent of the production listener."""
import time
class ConversationMode:
 def __init__(self,followup_seconds=8.0,clock=time.monotonic):
  self.followup_seconds=max(0.0,float(followup_seconds)); self.clock=clock; self.active_until=0.0
 def begin(self): self.active_until=self.clock()+self.followup_seconds
 def end(self): self.active_until=0.0
 def accepts_without_wake_word(self): return self.active_until>0.0 and self.clock()<=self.active_until
 def refresh(self):
  if self.accepts_without_wake_word(): self.begin()
  else:self.end()
