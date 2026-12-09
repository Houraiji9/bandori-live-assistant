"""Build unaltered grayscale title ROIs from preserved real screenshots."""
import hashlib,json,sys
from pathlib import Path
from PIL import Image,PngImagePlugin
import cv2
import numpy as np
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT))
from coop_line_recognition import normalize_catalog_title
from test_coop_catalog_line import RECORDED
SOURCES=[
 (793,ROOT/'验证/公开自由房双局/free-easy-20261115-002827/round-1-ready-observed.png',False),
 (672,ROOT/'验证/传说房EXIST实测/legend-exist-20261115063136/nav-0019.jpg',False),
 (184,ROOT/'验证/公开自由房双局/free-easy-photogate-20261115-0056/nav-0131.jpg',False),
 (14,ROOT/'验证/自由房不指定歌曲实测/free-easy-20261115T065156/replay-frames/prep-karma-easy.png',False),
 (25,RECORDED,False),
 (595,ROOT/'tests/fixtures/coop-short-title-20261115/title-1.png',True),
 (595,ROOT/'tests/fixtures/coop-short-title-20261115/title-2.png',True),
]
def main():
 seed=ROOT/'packaging/public-seed'
 catalog=json.loads((seed/'all.5.json').read_text(encoding='utf-8-sig'))
 target=seed/'templates/cn/music-ad';target.mkdir(parents=True,exist_ok=True)
 previous=target/'provenance.json'
 old=json.loads(previous.read_text(encoding='utf-8'))['templates'] if previous.exists() else []
 generated=[];manifest=[]
 for index,(sid,path,is_crop) in enumerate(SOURCES):
  with Image.open(path) as image:
   rgb=image.convert('RGB')
   box=(0,0,rgb.width,38) if is_crop else (round(.08*rgb.width),round(.75*rgb.height),round(.437*rgb.width),round(.803*rgb.height))
   title=Image.fromarray(cv2.cvtColor(np.asarray(rgb.crop(box)),cv2.COLOR_RGB2GRAY))
  key=normalize_catalog_title(catalog[str(sid)]['musicTitle'][0])
  filename=f'{sid}-raw-title-{index+1}.png'
  meta=PngImagePlugin.PngInfo();meta.add_text('bandori_title_key',key)
  meta.add_text('bandori_template_scope','complete-preparation-title')
  title.save(target/filename,pnginfo=meta);generated.append(filename)
  manifest.append(dict(file=filename,song_id=sid,title_key=key,source=str(path),source_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),source_box=list(box),derivation='recorded complete ROI converted to grayscale; no resize, lettering extraction or reconstructed border'))
 # Remove only prior generated names explicitly recorded by our manifest.
 for entry in old:
  name=entry['file']
  if Path(name).name!=name:raise ValueError('Unsafe previous manifest filename')
  if name not in generated:(target/name).unlink(missing_ok=True)
 previous.write_text(json.dumps({'templates':manifest,'boundary':'captured title ROI only; protected resources untouched'},ensure_ascii=False,indent=2),encoding='utf-8')
 print('Prepared',len(manifest),'unaltered title ROI templates')
if __name__=='__main__':main()
