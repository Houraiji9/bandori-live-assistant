"""First-beat detection for charts that start on horizontal SP arrows."""
import math

import cv2
import numpy as np

from vendor.maabang.chart_sync import FirstNoteLock, locate_note_y


def locate_arrow_y(image,lane,color):
    """Keep the centre of thick arrowheads; upstream's 18px cap loses wide SP heads."""
    from vendor.maabang.chart_sync import _corridor
    left,right,corridor=_corridor(lane)
    roi=image[60:555,left:right].astype(np.int16)
    blue,green,red=roi[:,:,0],roi[:,:,1],roi[:,:,2]
    if color=='orange':mask=(red>220)&(green>110)&(red-green>25)&(green-blue>20)
    elif color=='purple':mask=(blue>210)&(red>145)&(blue-red>15)&(red-green>15)
    else:return locate_note_y(image,lane,color)
    counts=(mask&corridor).sum(axis=1)
    ids=np.flatnonzero(counts>=np.maximum(5,np.arange(60,555)*.025))
    if not len(ids):return None
    groups=np.split(ids,np.where(np.diff(ids)>1)[0]+1)
    candidates=[]
    for group in groups:
        y=(float(group[0])+float(group[-1]))/2+60
        if 2<=len(group)<=max(12,y*.14):candidates.append(y)
    return max(candidates) if candidates else None


class DirectionalOpening:
    def __init__(self, arrows, options):
        self.heads = [(lane, color, FirstNoteLock()) for lane, color in arrows]
        self.center = options.center
        self.gap = options.gap
        self.line = options.touch_y
        self.last_stamp = None

    def feed_at(self, image, stamp):
        if self.last_stamp is not None and stamp <= self.last_stamp:
            return None
        self.last_stamp = stamp
        pixels = np.asarray(image)
        height, width = pixels.shape[:2]
        bgr = cv2.cvtColor(pixels,cv2.COLOR_RGB2BGR)
        # Map the user's judgment line and lane spacing to the upstream probe.
        sx, sy = 147.7/(width*self.gap), 590/(height*self.line)
        if abs(sx-1)>.002 or abs(sy-1)>.002 or abs(width*self.center-640)>1:
            matrix = np.float32([[sx,0,640-sx*width*self.center],[0,sy,0]])
            bgr = cv2.warpAffine(bgr,matrix,(1280,720))
        elif bgr.shape[:2] != (720,1280):
            bgr = cv2.resize(bgr,(1280,720))
        predictions = []
        for lane, color, lock in self.heads[:]:
            y = locate_arrow_y(bgr,lane,color)
            # Estimate the current scroll speed from this arrow. Brief gaps may
            # then be bridged by the upstream identity and arrival-time checks.
            if y is not None and len(lock.points)>=4:
                samples=np.asarray(lock.points[-8:]+[(stamp,y)])
                if np.ptp(samples[:,1])>=80:
                    times=samples[:,0]-stamp
                    scale,offset=np.polyfit(np.log(samples[:,1]/590),times,1)
                    residual=np.max(np.abs(times-(offset+scale*np.log(samples[:,1]/590))))
                    if .06 < scale < 2 and residual < .016:
                        lock.travel_scale=float(scale)
            try:
                hit = lock.observe(stamp,y)
            except ValueError:
                self.heads.remove((lane,color,lock))
                continue
            if hit is not None and y is not None and y>=440 and math.isfinite(hit['crossing']):
                predictions.append(hit['crossing'])
        if predictions and max(predictions)-min(predictions)<.040:
            return float(np.median(predictions))
        return None

