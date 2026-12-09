"""Recorded CN pause positives and non-pause negatives, offline only."""
from pathlib import Path
import json, unittest, hashlib
from PIL import Image
from vision import Vision
ROOT=Path(__file__).parent
class PauseRoiTests(unittest.TestCase):
 def test_recorded_samples(self):
  v=Vision();rows=[]
  paths=[(p,True) for p in (ROOT/'verification/coop-pause-replay').glob('*-first-pause.png')]
  b=ROOT/'验证/公开自由房双局'
  paths += [(b/p,False) for p in ('free-easy-20261115-002827/round-1-ready-observed.png','free-easy-20261115-002827/round-1-vote-observed.png','free-easy-handoff-20261115-0111/reward-overview.png','reward-multiple-anonymous.png')]
  for p,expected in paths:
   with Image.open(p) as im:hit=v.cooperative_pause(im.convert('RGB'))
   rows.append(dict(source=str(p.relative_to(ROOT)),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),expected=expected,hit=hit))
   self.assertEqual(bool(hit),expected,p)
  self.assertEqual(len(paths),6)
  self.assertIsNone(v.cooperative_pause(Image.new('RGB',(1600,720))))
  v.region='jp'
  with Image.open(paths[0][0]) as im:self.assertIsNone(v.cooperative_pause(im))
  self.rows=rows
if __name__=='__main__':
 case=PauseRoiTests('test_recorded_samples');case.test_recorded_samples()
 out=ROOT/'verification/cn-public-wait-alignment';out.mkdir(exist_ok=True)
 (out/'pause-samples.json').write_text(json.dumps(dict(roi=[1186,12,92,87],threshold=.7,rows=case.rows,limitations='Recorded same-device screenshots only; no live input or original encrypted templates.'),ensure_ascii=False,indent=2),encoding='utf8')
 unittest.main()
