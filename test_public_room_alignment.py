"""Offline comparison of verified original candidate rule and local foreground/identity guards."""
import json, hashlib, unittest
from pathlib import Path
import cv2, numpy as np
from PIL import Image, ImageEnhance
from vision import Vision
from public_room_entry import ROOM_MATCH_ORDER, ROOM_ROI, _center_room_templates, recognize_public_room
ROOT=Path(__file__).parent

def compare():
 v=Vision(); rows=[]
 samples=[]
 for name in ROOM_MATCH_ORDER:
  tier={"传说房间":"legend","自由房间":"free","新手房间":"beginner","首席房间":"chief"}[name]
  metadata=json.loads((ROOT/f"presets/cn/buttons/public-room-center-{tier}.json").read_text("utf8"))
  path=ROOT/metadata["source_image"]
  samples.append((name,path,None))
  samples.append((None,path,.55))
 for rel in ("verification/1.0.4-result-popups/event-milestone.png", "verification/1.0.5-recorded-two-round/free-easy-20261115-002827-unready.png", "verification/1.0.1-public-result/public-replay-result-live.png"):
  samples.append((None,ROOT/rel,None))
 for expected,path,brightness in samples:
  with Image.open(path) as im: image=im.convert("RGB")
  if brightness:image=ImageEnhance.Brightness(image).enhance(brightness)
  a=v._prepare(image); x,y,w,h=ROOM_ROI;c=cv2.cvtColor(a[y:y+h,x:x+w],cv2.COLOR_RGB2GRAY)
  scores={name:dict(correlation=float(cv2.matchTemplate(c,r,cv2.TM_CCOEFF_NORMED)[0,0]), foreground=1-float(cv2.matchTemplate(c,r,cv2.TM_SQDIFF_NORMED)[0,0])) for name,r in _center_room_templates().items()}
  first=next((n for n in ROOM_MATCH_ORDER if scores[n]["correlation"]>=.7),None)
  rows.append(dict(source=str(path.relative_to(ROOT)),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),synthetic_brightness=brightness,expected=expected,original_candidate_first=first,actual=recognize_public_room(v,image),scores=scores))
 return rows
class AlignmentTests(unittest.TestCase):
 def test_recorded_rooms_and_negative_pages(self):
  self.assertEqual(ROOM_ROI,(597,230,100,100))
  self.assertEqual(tuple(_center_room_templates()),ROOM_MATCH_ORDER)
  for row in compare():
   with self.subTest(source=row["source"],brightness=row["synthetic_brightness"]):self.assertEqual(row["actual"],row["expected"])
 def test_original_threshold_is_unsafe_for_self_captured_crops(self):
  rows=compare()
  self.assertTrue(any(r["expected"] and r["synthetic_brightness"] is None and r["original_candidate_first"]!=r["expected"] for r in rows))
if __name__=="__main__":
 rows=compare();out=ROOT/"verification/cn-room-roi-alignment";out.mkdir(exist_ok=True)
 (out/"comparison.json").write_text(json.dumps(dict(roi=ROOM_ROI,threshold=.7,rows=rows,limitations="Offline screenshots; dim negatives are synthetic brightness variants. Original encrypted templates were not used. Local .90 identity and squared-error foreground guards remain necessary."),ensure_ascii=False,indent=2),encoding="utf8")
 unittest.main()
