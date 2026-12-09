"""Independent audio timing experiment. No capture, UI, engine, or device changes.

Public reference download is opt-in and one song only. PCM never leaves this
process. A match locates a decoded reference sample, NOT chart zero or tap time.
This Win10 19045/Android12 host has no verified nondisruptive isolated capture.
"""
from dataclasses import dataclass,asdict,replace
from pathlib import Path
import hashlib,json,math,os,re,shutil,subprocess,sys,tempfile
import numpy as np

RATE=8000
class AudioEvidenceError(RuntimeError):pass


def capture_capabilities(android_sdk=None):
    build=sys.getwindowsversion().build if sys.platform=='win32' else None
    return dict(host_build=build,process_loopback_supported=build is not None and build>=20348,
                android_sdk=android_sdk,android_playback_duplicate_supported=type(android_sdk) is int and android_sdk>=33,
                capture_implemented=False,capture_started=False,
                reason='No verified isolated capture adapter is opened by this module; system-mix recording is not a fallback',
                sources=['https://learn.microsoft.com/en-us/samples/microsoft/windows-classic-samples/applicationloopbackaudio-sample/',
                         'https://github.com/Genymobile/scrcpy/blob/v3.3.1/doc/audio.md'])


def _get(url,path,limit):
    curl=shutil.which('curl.exe') or shutil.which('curl')
    if not curl:raise AudioEvidenceError('curl is required for the explicit public reference download')
    result=subprocess.run([curl,'--fail','--proto','=https','--max-redirs','0','--max-time','30',
        '--max-filesize',str(limit),'--silent','--show-error','--output',str(path),
        '--write-out','%{http_code}\n%{content_type}',url],capture_output=True,text=True,timeout=35,
        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    status=result.stdout.splitlines()
    if result.returncode or not status or status[0]!='200':raise AudioEvidenceError('Public reference unavailable: '+url)
    if not path.is_file() or path.stat().st_size>limit:raise AudioEvidenceError('Public resource exceeds limit')
    return status[1] if len(status)>1 else ''


def fetch_reference(song_id,cache_dir,region='jp'):
    """Fixed Bestdori HTTPS only; bgmId comes from this song's actual API JSON."""
    if type(song_id) is not int or not 0<song_id<1000000 or region not in ('jp','en','tw','cn','kr'):raise AudioEvidenceError('Invalid song/region')
    root=Path(cache_dir);root.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='one-bgm-',dir=str(root)) as directory:
        meta_path=Path(directory)/'song.json';api='https://bestdori.com/api/songs/%d.json'%song_id
        _get(api,meta_path,400000);meta=json.loads(meta_path.read_text(encoding='utf-8'))
        bgm=meta.get('bgmId')
        if not isinstance(bgm,str) or not re.fullmatch(r'bgm[1-9][0-9]{0,5}',bgm):raise AudioEvidenceError('Official metadata does not identify a supported BGM asset')
        url='https://bestdori.com/assets/%s/sound/%s_rip/%s.mp3'%(region,bgm,bgm)
        audio=Path(directory)/'audio.mp3';content_type=_get(url,audio,12000000)
        if 'audio/' not in content_type:raise AudioEvidenceError('Reference is not an audio resource')
        # Decode before publishing: an error page must never become an audio reference.
        pcm,decoded=decode_audio(audio)
        if len(pcm)<RATE*3:raise AudioEvidenceError('Reference is too short')
        target=root/('%d-%s-%s.mp3'%(song_id,region,bgm));digest=hashlib.sha256(audio.read_bytes()).hexdigest()
        os.replace(str(audio),str(target))
        receipt=dict(song_id=song_id,region=region,bgm_id=bgm,bgm_file=meta.get('bgmFile'),api_url=api,audio_url=url,
            encoded_sha256=digest,bytes=target.stat().st_size,metadata_sha256=hashlib.sha256(meta_path.read_bytes()).hexdigest(),
            decoded=decoded,api_length_seconds=meta.get('length'),chart_zero_in_reference_seconds=None,
            limitations=['Reference region/version is not assumed identical to the game until actual audio matches',
                         'First decoded sample is not assumed to equal chart zero'])
        target.with_suffix('.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
        return target,receipt


def decode_audio(path,rate=RATE):
    """Decode locally with PyAV. Keep priming/timestamp provenance; never trim silence."""
    import av
    parts=[];first_input_pts=None;first_output_pts=None
    with av.open(str(path)) as container:
        if not container.streams.audio:raise AudioEvidenceError('No audio stream')
        stream=container.streams.audio[0];resampler=av.AudioResampler(format='flt',layout='mono',rate=rate)
        input_rate=stream.codec_context.sample_rate
        for frame in container.decode(audio=0):
            if first_input_pts is None and frame.pts is not None:first_input_pts=float(frame.pts*frame.time_base)
            for output in resampler.resample(frame):
                if first_output_pts is None and output.pts is not None:first_output_pts=float(output.pts*output.time_base)
                parts.append(np.asarray(output.to_ndarray()).reshape(-1).astype(np.float32))
        for output in resampler.resample(None):parts.append(np.asarray(output.to_ndarray()).reshape(-1).astype(np.float32))
    pcm=np.concatenate(parts) if parts else np.empty(0,dtype=np.float32)
    return pcm,dict(rate=rate,input_rate=input_rate,samples=len(pcm),duration_seconds=len(pcm)/rate,
                   first_input_pts_seconds=first_input_pts,first_resampled_pts_seconds=first_output_pts,
                   reference_origin='first decoded sample; no silence trimming',decode_library='PyAV')


@dataclass(frozen=True)
class AudioMatch:
    reference_seconds:float
    wall_start:float
    duration:float
    correlation:float
    competing_peak:float
    timestamp_uncertainty_seconds:float
    sample_resolution_seconds:float
    source_kind:str


class AudioMatcher:
    """Bounded normalized FFT correlation, rejects silence and repeated ambiguity."""
    def __init__(self,reference,rate=RATE,min_correlation=.70,min_margin=.10):
        raw=np.asarray(reference,dtype=np.float64)
        if raw.ndim!=1 or type(rate) is not int:raise AudioEvidenceError('Reference must be mono PCM with an integer sample rate')
        self.reference=raw;self.rate=rate
        if self.rate<=0 or len(self.reference)<self.rate*3 or not np.isfinite(self.reference).all():raise AudioEvidenceError('Invalid decoded reference')
        self.sums=np.r_[0.,np.cumsum(self.reference)];self.squares=np.r_[0.,np.cumsum(self.reference*self.reference)]
        self.minimum=float(min_correlation);self.margin=float(min_margin);self._fft={}
        if not .5<=self.minimum<=1 or not .03<=self.margin<=1:raise AudioEvidenceError('Unsafe correlation/ambiguity thresholds')
    def match(self,pcm,wall_start,*,source_kind='local_file',timestamp_uncertainty=.0,search_seconds=None):
        if source_kind not in ('local_file','process_loopback','dedicated_endpoint','android_playback_duplicate'):raise AudioEvidenceError('Unapproved/unknown audio source kind')
        if not math.isfinite(wall_start) or not math.isfinite(timestamp_uncertainty) or timestamp_uncertainty<0:raise AudioEvidenceError('Invalid audio clock evidence')
        query=np.asarray(pcm,dtype=np.float64)
        if query.ndim!=1:raise AudioEvidenceError('Capture adapter must provide downmixed mono PCM at the reference rate')
        if source_kind!='local_file' and timestamp_uncertainty<=0:raise AudioEvidenceError('Live capture needs measured timestamp uncertainty')
        size=len(query);length=len(self.reference)
        if size<self.rate*2 or size>self.rate*12 or size>length or not np.isfinite(query).all():return None
        query=query-query.mean();energy=float(query@query)
        if energy/size<1e-8:return None
        nfft=1<<(length+size-2).bit_length()
        if nfft not in self._fft:
            self._fft={nfft:np.fft.rfft(self.reference,nfft)}
        numerator=np.fft.irfft(self._fft[nfft]*np.conj(np.fft.rfft(query,nfft)),nfft)[:length-size+1]
        local_sums=self.sums[size:]-self.sums[:-size]
        variance=self.squares[size:]-self.squares[:-size]-local_sums*local_sums/size
        score=np.full(len(numerator),-1.,dtype=np.float64)
        valid=variance>1e-10;score[valid]=numerator[valid]/np.sqrt(variance[valid]*energy)
        if search_seconds is not None:
            low,high=search_seconds
            if not all(math.isfinite(v) for v in (low,high)) or low>high:raise AudioEvidenceError('Invalid search interval')
            score[:max(0,int(low*self.rate))]=-1;score[min(len(score),max(0,int(high*self.rate)+1)):]=-1
        index=int(np.argmax(score));peak=float(score[index]);competitors=score.copy();gap=round(.25*self.rate)
        competitors[max(0,index-gap):min(len(score),index+gap+1)]=-1
        second=float(competitors.max())
        if peak<self.minimum or peak-second<self.margin:return None
        return AudioMatch(index/self.rate,float(wall_start),size/self.rate,peak,second,float(timestamp_uncertainty),1/self.rate,source_kind)


class AudioVisualProbe:
    """Diagnostic relative audio/video phase, no scheduling correction output.

    visual_chart_seconds must be read at the match's SAME QPC wall_start.
    A reference/chart leading offset and audio/video latency are not identifiable
    separately from this difference. Independent alignment proof is still needed.
    """
    def __init__(self):self.rows=[]
    def observe(self,match,visual_chart_seconds,visual_uncertainty=.0):
        if not isinstance(match,AudioMatch) or not math.isfinite(visual_chart_seconds) or not math.isfinite(visual_uncertainty) or visual_uncertainty<0:raise AudioEvidenceError('Invalid synchronized evidence')
        if self.rows and match.wall_start-self.rows[-1]['wall']<1:return self.report()
        self.rows.append(dict(wall=match.wall_start,reference=match.reference_seconds,visual=float(visual_chart_seconds),
             delta=match.reference_seconds-visual_chart_seconds,uncertainty=match.timestamp_uncertainty_seconds+visual_uncertainty,correlation=match.correlation))
        return self.report()
    def observe_crossing(self,match,chart_seconds,crossing_wall,visual_uncertainty=.0):
        """Compare an actual identified note crossing within the matched PCM window.

        This uses the decoded reference's position at that observed wall time;
        it does not require or manufacture a chart-zero/BGM-zero equivalence.
        """
        if not isinstance(match,AudioMatch) or not math.isfinite(crossing_wall):raise AudioEvidenceError('Invalid crossing timestamp')
        elapsed=crossing_wall-match.wall_start
        if not 0<=elapsed<=match.duration:raise AudioEvidenceError('Visual crossing is outside the matched audio window')
        at_crossing=replace(match,reference_seconds=match.reference_seconds+elapsed,wall_start=crossing_wall)
        return self.observe(at_crossing,chart_seconds,visual_uncertainty)

    def report(self):
        if len(self.rows)<3:return dict(status='insufficient_evidence',matches=len(self.rows),absolute_correction_seconds=None)
        values=np.array([r['delta'] for r in self.rows]);center=float(np.median(values));mad=float(np.median(np.abs(values-center)))
        slopes=[(b['delta']-a['delta'])/(b['wall']-a['wall']) for i,a in enumerate(self.rows) for b in self.rows[i+1:] if b['wall']-a['wall']>=2]
        return dict(status='diagnostic_only',matches=len(self.rows),audio_minus_visual_seconds=center,mad_seconds=mad,
             worst_timestamp_uncertainty_seconds=max(r['uncertainty'] for r in self.rows),
             observed_relative_drift_ppm=float(np.median(slopes))*1e6 if slopes else None,
             absolute_correction_seconds=None,rows=list(self.rows),
             reason='Unknown chart/BGM leading offset and output/video latency remain confounded; never apply this as tap delay')


def main():
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--preflight',action='store_true');p.add_argument('--android-sdk',type=int)
    p.add_argument('--fetch-song',type=int);p.add_argument('--region',default='jp');p.add_argument('--cache',type=Path,default=Path('tmp/audio-sync-experiment'))
    p.add_argument('--reference',type=Path);p.add_argument('--query',type=Path);p.add_argument('--wall-start',type=float)
    a=p.parse_args()
    if a.fetch_song:
        path,receipt=fetch_reference(a.fetch_song,a.cache,a.region);print(json.dumps({'path':str(path.resolve()),**receipt},ensure_ascii=False,indent=2));return
    if a.reference and a.query:
        if a.wall_start is None:p.error('--wall-start must identify the first query sample; file-open time is not a capture timestamp')
        reference,_=decode_audio(a.reference);query,_=decode_audio(a.query)
        match=AudioMatcher(reference).match(query,a.wall_start)
        print(json.dumps(asdict(match) if match else {'status':'unmatched_or_ambiguous'},indent=2));return
    print(json.dumps(capture_capabilities(a.android_sdk),indent=2))
if __name__=='__main__':main()
