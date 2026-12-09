"""Adaptive voice activity detection; independent of the stable audio loop."""
from collections import deque
import math
class AdaptiveVAD:
 def __init__(self,threshold=0.018,noise_multiplier=2.8,min_threshold=0.008,max_threshold=0.12,hangover_frames=5):
  self.base=threshold; self.multiplier=noise_multiplier; self.minimum=min_threshold; self.maximum=max_threshold
  self.hangover_frames=max(1,hangover_frames); self.noise=deque(maxlen=80); self.active=False; self._hangover=0
 @staticmethod
 def rms(samples):
  values=list(samples)
  return min(math.sqrt(sum(float(x)*float(x) for x in values)/len(values)),1.0) if values else 0.0
 @property
 def threshold(self):
  floor=sorted(self.noise)[len(self.noise)//2] if self.noise else 0.0
  return min(self.maximum,max(self.minimum,self.base,floor*self.multiplier))
 def process(self,level):
  level=max(0.0,min(float(level),1.0)); cutoff=self.threshold
  if level>=cutoff: self.active=True; self._hangover=self.hangover_frames
  elif self.active and self._hangover:
   self._hangover-=1
   if not self._hangover:self.active=False
  else:self.noise.append(level); self.active=False
  return self.active
