"""Load narrowly scoped upstream startup controls; never sends device input."""
from pathlib import Path


def load_startup_templates(vision, region):
    # Existing user-recorded region templates remain usable for both servers.
    # The bundled source was verified only for CN; never apply it to JP.
    if region != 'cn' or not isinstance(getattr(vision,'buttons',None),dict):
        return
    from vision import _gray
    root=Path(__file__).parent/'vendor/maabangdream/startup'
    for name,file in [('恢复标题开始','login_tap_to_start.png'),
                      ('恢复登录下一步','login_next.png'),
                      ('恢复大厅演出','home_live.png')]:
        if name not in vision.buttons:
            vision.buttons[name]=[_gray(root/file)]


def japanese_title_control(vision, image):
    """Two independent exact OCR anchors, only while recovering the JP title."""
    import re
    def normal(value):return re.sub(r'[^a-z0-9ぁ-んァ-ヶ一-龥]','',str(value).casefold())
    words=vision.texts(image)
    logo=any(normal(text) in ('bangdream','ガールズバンドパーティ','ガールズバンドパーティー')
             and score>=.94 and .02<x<.98 and .02<y<.75 for text,x,y,score in words)
    if not logo:return None
    hits=[('恢复日服标题开始',x,y,score) for text,x,y,score in words
          if normal(text)=='taptostart' and score>=.96 and .2<x<.8 and .45<y<.95]
    return hits[0] if len(hits)==1 else None
